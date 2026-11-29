import stripe
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from book.models import Book
from borrowing.models import Borrowing

BORROWINGS_URL = reverse("borrowing:borrowing-list")


def return_url(borrowing_id: int) -> str:
    return reverse("borrowing:borrowing-return-book", args=[borrowing_id])


class BorrowingApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            email="borrower@library.com",
            first_name="Sam",
            last_name="Reader",
            password="Password123",
        )
        self.other_user = get_user_model().objects.create_user(
            email="other@library.com",
            first_name="Other",
            last_name="Reader",
            password="Password123",
        )
        self.admin = get_user_model().objects.create_superuser(
            email="staff@library.com",
            first_name="Staff",
            last_name="Admin",
            password="AdminPassword123",
        )
        self.book = Book.objects.create(
            title="Dune",
            author="Frank Herbert",
            cover=Book.CoverType.HARD,
            inventory=2,
            daily_fee=Decimal("1.00"),
        )
        self.client.force_authenticate(user=self.user)

    @patch("borrowing.views.async_task")
    @patch("borrowing.serializers.create_stripe_session")
    def test_create_borrowing_decreases_inventory(self, mock_stripe, mock_async_task):
        expected_date = timezone.now().date() + timedelta(days=5)
        payload = {
            "book": self.book.id,
            "expected_return_date": expected_date.isoformat(),
        }
        res = self.client.post(BORROWINGS_URL, payload)

        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.book.refresh_from_db()
        self.assertEqual(self.book.inventory, 1)
        mock_stripe.assert_called_once()
        mock_async_task.assert_called_once()

    def test_create_borrowing_out_of_stock_fails(self):
        self.book.inventory = 0
        self.book.save()

        expected_date = timezone.now().date() + timedelta(days=3)
        res = self.client.post(
            BORROWINGS_URL,
            {
                "book": self.book.id,
                "expected_return_date": expected_date.isoformat(),
            },
        )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_return_book_increases_inventory_and_blocks_double_return(self):
        borrowing = Borrowing.objects.create(
            user=self.user,
            book=self.book,
            expected_return_date=timezone.now().date() + timedelta(days=3),
        )
        initial_inventory = self.book.inventory

        res = self.client.post(return_url(borrowing.id))
        self.assertEqual(res.status_code, status.HTTP_200_OK)

        borrowing.refresh_from_db()
        self.book.refresh_from_db()
        self.assertEqual(borrowing.actual_return_date, timezone.now().date())
        self.assertEqual(self.book.inventory, initial_inventory + 1)

        second_res = self.client.post(return_url(borrowing.id))
        self.assertEqual(second_res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_filter_borrowings_by_is_active_and_user_visibility(self):
        active_borrowing = Borrowing.objects.create(
            user=self.user,
            book=self.book,
            expected_return_date=timezone.now().date() + timedelta(days=4),
        )
        returned_borrowing = Borrowing.objects.create(
            user=self.user,
            book=self.book,
            expected_return_date=timezone.now().date() + timedelta(days=4),
            actual_return_date=timezone.now().date(),
        )
        other_borrowing = Borrowing.objects.create(
            user=self.other_user,
            book=self.book,
            expected_return_date=timezone.now().date() + timedelta(days=4),
        )

        res_all_own = self.client.get(BORROWINGS_URL)
        self.assertEqual(len(res_all_own.data["results"]), 2)

        res_active = self.client.get(BORROWINGS_URL, {"is_active": "true"})
        self.assertEqual(len(res_active.data["results"]), 1)
        self.assertEqual(res_active.data["results"][0]["id"], active_borrowing.id)

        res_inactive = self.client.get(BORROWINGS_URL, {"is_active": "false"})
        self.assertEqual(len(res_inactive.data["results"]), 1)
        self.assertEqual(res_inactive.data["results"][0]["id"], returned_borrowing.id)

        self.client.force_authenticate(user=self.admin)
        res_admin_filtered = self.client.get(
            BORROWINGS_URL, {"user_id": self.other_user.id}
        )
        self.assertEqual(len(res_admin_filtered.data["results"]), 1)
        self.assertEqual(
            res_admin_filtered.data["results"][0]["id"], other_borrowing.id
        )

    @patch("borrowing.views.async_task")
    @patch("borrowing.serializers.create_stripe_session")
    def test_create_borrowing_succeeds_even_if_stripe_fails(
        self, mock_stripe, mock_async_task
    ):
        mock_stripe.side_effect = stripe.StripeError("Stripe API timeout")
        expected_date = timezone.now().date() + timedelta(days=5)
        payload = {
            "book": self.book.id,
            "expected_return_date": expected_date.isoformat(),
        }
        res = self.client.post(BORROWINGS_URL, payload)

        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.book.refresh_from_db()
        self.assertEqual(self.book.inventory, 1)
