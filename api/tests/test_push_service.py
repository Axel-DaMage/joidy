"""Unit tests for push_service — WebPush wrapper.

Mocks the pywebpush.webpush HTTP call so no real network/FCM traffic occurs.
Covers successful send and failure (WebPushException) handling.
"""

import ipaddress
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

# Stub sqlite_vec before importing app modules (matches conftest pattern).
if "sqlite_vec" not in sys.modules:
    _stub = types.ModuleType("sqlite_vec")
    _stub.__dict__["load"] = lambda _conn: None
    sys.modules["sqlite_vec"] = _stub

from config import settings
from database import Base
from models.push_subscription import PushSubscription
from pywebpush import WebPushException
from services.push_service import send_push_to_user
from services.url_security import URLValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker


class PushServiceTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)
        self._orig_key = settings.vapid_private_key
        self._orig_email = settings.vapid_claim_email
        settings.vapid_private_key = "test-vapid-key"
        settings.vapid_claim_email = "test@example.com"
        # Endpoints are re-validated (incl. DNS) at send time (#1316); stub
        # resolution to a public IP so no real DNS/network is needed.
        self._dns_patcher = patch(
            "services.url_security._resolve_ips",
            return_value={ipaddress.ip_address("93.184.216.34")},
        )
        self._dns_patcher.start()

    def tearDown(self) -> None:
        self._dns_patcher.stop()
        settings.vapid_private_key = self._orig_key
        settings.vapid_claim_email = self._orig_email
        self.engine.dispose()

    def _add_subscription(self, db, user_id=1):
        sub = PushSubscription(
            user_id=user_id,
            endpoint="https://fcm.googleapis.com/fcm/send/abc123",
            p256dh="p256dh-key",
            auth="auth-key",
        )
        db.add(sub)
        db.commit()
        return sub


class SendPushSuccessTest(PushServiceTestBase):
    @patch("services.push_service.webpush")
    def test_successful_push_to_single_subscription(self, mock_webpush):
        db = self.Session()
        self._add_subscription(db)

        send_push_to_user(db, user_id=1, title="Hello", body="World")

        mock_webpush.assert_called_once()
        call_kwargs = mock_webpush.call_args
        self.assertEqual(
            call_kwargs.kwargs["subscription_info"]["endpoint"],
            "https://fcm.googleapis.com/fcm/send/abc123",
        )
        import json

        self.assertEqual(json.loads(call_kwargs.kwargs["data"]), {"title": "Hello", "body": "World"})
        self.assertEqual(call_kwargs.kwargs["vapid_private_key"], "test-vapid-key")
        db.close()

    @patch("services.push_service.webpush")
    def test_successful_push_to_multiple_subscriptions(self, mock_webpush):
        db = self.Session()
        self._add_subscription(db, user_id=1)
        self._add_subscription(db, user_id=1)

        send_push_to_user(db, user_id=1, title="Hi", body="There")

        self.assertEqual(mock_webpush.call_count, 2)
        db.close()

    @patch("services.push_service.webpush")
    def test_no_subscriptions_does_not_call_webpush(self, mock_webpush):
        db = self.Session()
        send_push_to_user(db, user_id=999, title="Nope", body="Nobody")
        mock_webpush.assert_not_called()
        db.close()


class SendPushFailureTest(PushServiceTestBase):
    @patch("services.push_service.webpush")
    def test_webpush_exception_does_not_raise(self, mock_webpush):
        mock_webpush.side_effect = WebPushException("Boom", response=MagicMock())
        db = self.Session()
        self._add_subscription(db)

        # Should not raise — failure is logged, not propagated.
        send_push_to_user(db, user_id=1, title="Hi", body="Fail")
        mock_webpush.assert_called_once()
        db.close()

    @patch("services.push_service.webpush")
    def test_failure_on_one_sub_continues_to_next(self, mock_webpush):
        mock_webpush.side_effect = [
            WebPushException("first fails", response=MagicMock()),
            None,  # second succeeds
        ]
        db = self.Session()
        self._add_subscription(db, user_id=1)
        self._add_subscription(db, user_id=1)

        send_push_to_user(db, user_id=1, title="Hi", body="Mixed")
        self.assertEqual(mock_webpush.call_count, 2)
        db.close()

    @patch("services.push_service.webpush")
    def test_transport_exception_does_not_raise(self, mock_webpush):
        """#2352: pywebpush POSTs via requests — ConnectionError/Timeout/SSLError
        escape WebPushException's net and must not propagate."""
        mock_webpush.side_effect = ConnectionError("push endpoint unreachable")
        db = self.Session()
        self._add_subscription(db)

        send_push_to_user(db, user_id=1, title="Hi", body="Fail")
        mock_webpush.assert_called_once()
        db.close()

    @patch("services.push_service.webpush")
    def test_crypto_exception_does_not_raise(self, mock_webpush):
        """#2352: VAPID/crypto failures on malformed stored p256dh/auth keys
        surface as plain exceptions, not WebPushException."""
        mock_webpush.side_effect = ValueError("malformed p256dh key")
        db = self.Session()
        self._add_subscription(db)

        send_push_to_user(db, user_id=1, title="Hi", body="Fail")
        mock_webpush.assert_called_once()
        db.close()

    @patch("services.push_service.webpush")
    def test_transport_failure_on_one_sub_continues_to_next(self, mock_webpush):
        """A per-subscription transport failure must not abort the remaining
        sends (#2352)."""
        mock_webpush.side_effect = [
            TimeoutError("push endpoint timed out"),
            None,  # second succeeds
        ]
        db = self.Session()
        self._add_subscription(db, user_id=1)
        self._add_subscription(db, user_id=1)

        send_push_to_user(db, user_id=1, title="Hi", body="Mixed")
        self.assertEqual(mock_webpush.call_count, 2)
        db.close()


class PushLogRedactionTest(PushServiceTestBase):
    """#2277: the endpoint URL is bearer-capable — logs must carry only its host."""

    @patch("services.push_service.webpush")
    def test_failed_push_logs_host_not_full_endpoint(self, mock_webpush):
        mock_webpush.side_effect = WebPushException("Boom", response=MagicMock())
        db = self.Session()
        self._add_subscription(db)

        with self.assertLogs("services.push_service", level="ERROR") as logs:
            send_push_to_user(db, user_id=1, title="Hi", body="Fail")

        out = "\n".join(logs.output)
        self.assertIn("fcm.googleapis.com", out)
        self.assertNotIn("/fcm/send/abc123", out)
        db.close()

    @patch("services.push_service.validate_public_https_url")
    def test_skipped_push_logs_host_not_full_endpoint(self, mock_validate):
        mock_validate.side_effect = URLValidationError("resolves to a non-public address")
        db = self.Session()
        self._add_subscription(db)

        with self.assertLogs("services.push_service", level="WARNING") as logs:
            send_push_to_user(db, user_id=1, title="Hi", body="Skip")

        out = "\n".join(logs.output)
        self.assertIn("fcm.googleapis.com", out)
        self.assertNotIn("/fcm/send/abc123", out)
        db.close()


class SendPushNoVapidKeyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)
        self._orig_key = settings.vapid_private_key
        settings.vapid_private_key = ""

    def tearDown(self) -> None:
        settings.vapid_private_key = self._orig_key
        self.engine.dispose()

    @patch("services.push_service.webpush")
    def test_no_vapid_key_skips_push(self, mock_webpush):
        db = self.Session()
        sub = PushSubscription(
            user_id=1,
            endpoint="https://example.com/endpoint",
            p256dh="key",
            auth="auth",
        )
        db.add(sub)
        db.commit()

        send_push_to_user(db, user_id=1, title="Skip", body="Me")
        mock_webpush.assert_not_called()
        db.close()


if __name__ == "__main__":
    unittest.main()
