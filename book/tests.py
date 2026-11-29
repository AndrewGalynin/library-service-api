from decimal import Decimal
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient

from book.models import Book
from book.serializers import BookSerializer

BOOKS_URL = reverse("book:book-list")


def sample_book(**params) -> Book:
    defaults = {
        "title": "Clean Architecture",
        "author": "Robert C. Martin",
        "cover": Book.CoverType.HARD,
        "inventory": 5,
        "daily_fee": Decimal("0.75"),
    }
    defaults.update(params)
    return Book.objects.create(**defaults)


def detail_url(book_id: int) -> str:
    return reverse("book:book-detail", args=[book_id])


class PublicBookApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_list_books_public_access(self):
        sample_book(title="Book One")
        sample_book(title="Book Two")

        res = self.client.get(BOOKS_URL)
        books = Book.objects.all()
        serializer = BookSerializer(books, many=True)

        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["results"], serializer.data)

    def test_retrieve_book_detail_public_access(self):
        book = sample_book()
        res = self.client.get(detail_url(book.id))

        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["title"], book.title)

    def test_create_book_unauthenticated_forbidden(self):
        payload = {
            "title": "Forbidden Book",
            "author": "Author",
            "cover": "SOFT",
            "inventory": 3,
            "daily_fee": "0.50",
        }
        res = self.client.post(BOOKS_URL, payload)
        self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)


class PrivateBookApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            email="reader@library.com",
            first_name="Regular",
            last_name="User",
            password="Password123",
        )
        self.client.force_authenticate(user=self.user)

    def test_create_book_regular_user_forbidden(self):
        payload = {
            "title": "Forbidden Book",
            "author": "Author",
            "cover": "SOFT",
            "inventory": 3,
            "daily_fee": "0.50",
        }
        res = self.client.post(BOOKS_URL, payload)
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

    def test_delete_book_regular_user_forbidden(self):
        book = sample_book()
        res = self.client.delete(detail_url(book.id))
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)


class AdminBookApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = get_user_model().objects.create_superuser(
            email="admin@library.com",
            first_name="Admin",
            last_name="User",
            password="AdminPassword123",
        )
        self.client.force_authenticate(user=self.admin)

    def test_create_book_admin_success(self):
        payload = {
            "title": "Refactoring",
            "author": "Martin Fowler",
            "cover": "HARD",
            "inventory": 4,
            "daily_fee": "1.10",
        }
        res = self.client.post(BOOKS_URL, payload)

        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertTrue(Book.objects.filter(title="Refactoring").exists())

    def test_partial_update_book_admin_success(self):
        book = sample_book(inventory=5)
        res = self.client.patch(detail_url(book.id), {"inventory": 10})

        self.assertEqual(res.status_code, status.HTTP_200_OK)
        book.refresh_from_db()
        self.assertEqual(book.inventory, 10)

    def test_delete_book_admin_success(self):
        book = sample_book()
        res = self.client.delete(detail_url(book.id))

        self.assertEqual(res.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Book.objects.filter(id=book.id).exists())
