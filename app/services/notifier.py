import logging
from collections.abc import Sequence
from dataclasses import dataclass
from email.message import EmailMessage

import aiosmtplib
import httpx
from jinja2 import Environment

from app.config import get_settings

logger = logging.getLogger(__name__)

_EMAIL = Environment(autoescape=True).from_string("""\
<div style="font-family: Arial, sans-serif; max-width: 680px; color: #1f2933">
  <h2>{{ report.title }}</h2>
  <h3>Summary</h3>
  <p>{{ report.summary }}</p>
  <h3>Key decisions</h3>
  {% if report.key_decisions %}
  <ul>{% for decision in report.key_decisions %}<li>{{ decision }}</li>{% endfor %}</ul>
  {% else %}<p>No decisions were recorded.</p>{% endif %}
  <h3>Action items</h3>
  {% if report.action_items %}
  <table cellpadding="8" style="border-collapse: collapse; width: 100%" border="1">
    <tr align="left"><th>Task</th><th>Owner</th><th>Deadline</th><th>Priority</th></tr>
    {% for item in report.action_items %}
    <tr><td>{{ item.task }}</td><td>{{ item.owner or "Unassigned" }}</td>
    <td>{{ item.deadline or "None" }}</td><td>{{ item.priority }}</td></tr>
    {% endfor %}
  </table>
  {% else %}<p>No action items were recorded.</p>{% endif %}
</div>
""")


@dataclass(frozen=True)
class MeetingReport:
    title: str
    summary: str
    key_decisions: Sequence[str]
    action_items: Sequence[dict]


class Notifier:
    """Sends reports. Failures are logged and never raised."""

    async def send(self, report: MeetingReport, emails: Sequence[str]) -> None:
        for channel, send in (
            ("email", self._send_email(report, emails)),
            ("Slack", self._send_slack(report)),
        ):
            try:
                await send
            except Exception as exc:
                # Only the type: httpx errors contain the secret webhook URL.
                logger.error("Sending the %s notification failed: %s", channel, type(exc).__name__)

    async def _send_email(self, report: MeetingReport, emails: Sequence[str]) -> None:
        if not emails:
            return
        settings = get_settings()
        sender = settings.smtp_from or settings.smtp_user
        if not settings.smtp_host or not sender:
            logger.warning("SMTP is not configured; skipping email")
            return
        implicit_tls = settings.smtp_port == 465
        # Never send credentials unencrypted; otherwise use STARTTLS if offered.
        start_tls = True if settings.smtp_user and not implicit_tls else None
        await aiosmtplib.send(
            build_email(report, sender, emails),
            hostname=settings.smtp_host,
            port=settings.smtp_port,
            username=settings.smtp_user or None,
            password=settings.smtp_password or None,
            use_tls=implicit_tls,
            start_tls=False if implicit_tls else start_tls,
            timeout=30,
        )
        logger.info("Sent email to %d recipient(s)", len(emails))

    async def _send_slack(self, report: MeetingReport) -> None:
        url = get_settings().slack_webhook_url
        if not url:
            logger.warning("Slack is not configured; skipping Slack message")
            return
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(url, json={"text": build_slack_text(report)})
            response.raise_for_status()
        logger.info("Sent Slack message")


def build_email(report: MeetingReport, sender: str, emails: Sequence[str]) -> EmailMessage:
    message = EmailMessage()
    message["Subject"] = f"Meeting notes: {' '.join(report.title.split())}"
    message["From"] = sender
    message["To"] = ", ".join(emails)
    message.set_content(build_text(report))
    message.add_alternative(_EMAIL.render(report=report), subtype="html")
    return message


def _action_lines(report: MeetingReport) -> list[str]:
    return [
        f"- {item['task']} ({item['owner'] or 'Unassigned'}, "
        f"due {item['deadline'] or 'not set'}, {item['priority']})"
        for item in report.action_items
    ] or ["- None"]


def build_text(report: MeetingReport) -> str:
    decisions = [f"- {decision}" for decision in report.key_decisions] or ["- None"]
    return "\n".join(
        [
            report.title,
            "",
            report.summary,
            "",
            "Key decisions",
            *decisions,
            "",
            "Action items",
            *_action_lines(report),
        ]
    )


def _slack_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def build_slack_text(report: MeetingReport) -> str:
    lines = [report.summary, "", "Action items:", *_action_lines(report)]
    return f"*{_slack_escape(report.title)}*\n{_slack_escape(chr(10).join(lines))}"
