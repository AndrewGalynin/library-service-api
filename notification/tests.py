from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from book.models import Book
from borrowing.models import Borrowing
from notification.tasks import check_overdue_borrowings
from notification.telegram import send_telegram_message


class NotificationTests(TestCase):
    @override_settings(
        TELEGRAM_BOT_TOKEN="fake-bot-token",
        TELEGRAM_CHAT_ID="999999",
    )
    @patch("notification.telegram.requests.post")
    def test_send_telegram_message_success(self, mock_post):
        mock_post.return_value.status_code = 200
        result = send_telegram_message("Test notification")

        self.assertTrue(result)
        mock_post.assert_called_once()

    @patch("notification.tasks.send_telegram_message")
    def test_check_overdue_borrowings_no_overdue(self, mock_send):
        user = get_user_model().objects.create_user(
            email="timely@library.com",
            first_name="Tim",
            last_name="Lee",
            password="Password123",
        )
        book = Book.objects.create(
            title="Python Crash Course",
            author="Eric Matthes",
            cover=Book.CoverType.SOFT,
            inventory=3,
            daily_fee=Decimal("0.60"),
        )
        Borrowing.objects.create(
            user=user,
            book=book,
            expected_return_date=timezone.now().date() + timedelta(days=3),
        )

        check_overdue_borrowings()
        mock_send.assert_called_once_with("No borrowings overdue today!")
