import base64
import io
from email.message import EmailMessage
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

SCOPES = [
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/calendar.events",
]

BASE_DIR = Path(__file__).resolve().parent
CREDENTIALS_FILE = BASE_DIR / "credentials.json"
TOKEN_FILE = BASE_DIR / "token.json"


def get_credentials() -> Credentials:
    creds = None
    if TOKEN_FILE.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not CREDENTIALS_FILE.exists():
                raise FileNotFoundError(f"Missing {CREDENTIALS_FILE}")
            flow = InstalledAppFlow.from_client_secrets_file(
                str(CREDENTIALS_FILE), SCOPES
            )
            creds = flow.run_local_server(port=0)
        TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")
    return creds


def create_gmail_draft(to_email: str, subject: str, body_text: str) -> dict:
    creds = get_credentials()
    service = build("gmail", "v1", credentials=creds)

    msg = EmailMessage()
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(body_text)

    raw_message = base64.urlsafe_b64encode(msg.as_bytes()).decode("utf-8")
    draft = (
        service.users()
        .drafts()
        .create(userId="me", body={"message": {"raw": raw_message}})
        .execute()
    )
    return {"draft_id": draft.get("id"), "subject": subject, "to": to_email}


def find_and_read_drive_file(name_contains: str = "Policy") -> dict:
    creds = get_credentials()
    service = build("drive", "v3", credentials=creds)

    safe_name = name_contains.replace("'", "\\'")
    query = (
        f"name contains '{safe_name}' "
        "and trashed = false "
        "and mimeType != 'application/vnd.google-apps.folder' "
        "and mimeType != 'application/vnd.google-apps.shortcut'"
    )
    results = (
        service.files()
        .list(q=query, pageSize=5, fields="files(id, name, mimeType)")
        .execute()
    )
    files = results.get("files", [])
    if not files:
        return {"found": False, "query": name_contains, "files": []}

    target = next(
        (f for f in files if f.get("mimeType") == "application/pdf"), files[0]
    )
    file_id = target["id"]
    mime_type = target.get("mimeType", "")

    if mime_type == "application/vnd.google-apps.document":
        content_bytes = (
            service.files()
            .export(fileId=file_id, mimeType="text/plain")
            .execute()
        )
        preview = content_bytes.decode("utf-8", errors="replace")[:1500]
    elif mime_type.startswith("application/vnd.google-apps."):
        content_bytes = (
            service.files()
            .export(fileId=file_id, mimeType="application/pdf")
            .execute()
        )
        preview = f"Exported Google file as PDF ({len(content_bytes)} bytes)"
    else:
        request = service.files().get_media(fileId=file_id)
        buffer = io.BytesIO()
        downloader = MediaIoBaseDownload(buffer, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()
        raw_bytes = buffer.getvalue()
        if mime_type == "application/pdf":
            preview = f"PDF downloaded ({len(raw_bytes)} bytes)"
        else:
            preview = raw_bytes.decode("utf-8", errors="replace")[:1500]

    return {
        "found": True,
        "file_id": file_id,
        "name": target["name"],
        "mime_type": mime_type,
        "preview": preview,
    }


def create_claim_sla_event(
    title: str,
    description: str,
    start_iso: str,
    end_iso: str,
    timezone: str = "Asia/Kolkata",
) -> dict:
    creds = get_credentials()
    service = build("calendar", "v3", credentials=creds)

    event_body = {
        "summary": title,
        "description": description,
        "start": {"dateTime": start_iso, "timeZone": timezone},
        "end": {"dateTime": end_iso, "timeZone": timezone},
    }
    created = (
        service.events()
        .insert(calendarId="primary", body=event_body)
        .execute()
    )
    return {
        "event_id": created.get("id"),
        "summary": created.get("summary"),
        "html_link": created.get("htmlLink"),
    }