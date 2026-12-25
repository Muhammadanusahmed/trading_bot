import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import email_utils  # noqa: E402


@pytest.fixture(autouse=True)
def sent_emails(monkeypatch):
    """No test ever sends real mail: email_utils.send_email records into this list."""
    sent = []
    monkeypatch.setattr(email_utils, "send_email", lambda subject, body, agent=None: sent.append((subject, body)))
    return sent
