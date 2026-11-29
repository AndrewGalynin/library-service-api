from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient

CREATE_USER_URL = reverse("user:create")
TOKEN_URL = reverse("user:token_obtain_pair")
TOKEN_REFRESH_URL = reverse("user:token_refresh")
ME_URL = reverse("user:manage")


class PublicUserApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_create_user_success(self):
        payload = {
            "email": "test@library.com",
            "first_name": "John",
            "last_name": "Doe",
            "password": "StrongPassword123",
        }
        res = self.client.post(CREATE_USER_URL, payload)

        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        user = get_user_model().objects.get(email=payload["email"])
        self.assertTrue(user.check_password(payload["password"]))
        self.assertNotIn("password", res.data)

    def test_create_user_duplicate_email_fails(self):
        payload = {
            "email": "duplicate@library.com",
            "first_name": "Jane",
            "last_name": "Doe",
            "password": "StrongPassword123",
        }
        get_user_model().objects.create_user(**payload)
        res = self.client.post(CREATE_USER_URL, payload)

        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_obtain_and_refresh_jwt_token(self):
        user_data = {
            "email": "jwt@library.com",
            "first_name": "Alice",
            "last_name": "Smith",
            "password": "StrongPassword123",
        }
        get_user_model().objects.create_user(**user_data)

        token_res = self.client.post(
            TOKEN_URL,
            {"email": user_data["email"], "password": user_data["password"]},
        )
        self.assertEqual(token_res.status_code, status.HTTP_200_OK)
        self.assertIn("access", token_res.data)
        self.assertIn("refresh", token_res.data)

        refresh_res = self.client.post(
            TOKEN_REFRESH_URL,
            {"refresh": token_res.data["refresh"]},
        )
        self.assertEqual(refresh_res.status_code, status.HTTP_200_OK)
        self.assertIn("access", refresh_res.data)

    def test_retrieve_profile_unauthenticated_fails(self):
        res = self.client.get(ME_URL)
        self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)


class PrivateUserApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = get_user_model().objects.create_user(
            email="private@library.com",
            first_name="Bob",
            last_name="Brown",
            password="StrongPassword123",
        )
        self.client.force_authenticate(user=self.user)

    def test_retrieve_profile_success(self):
        res = self.client.get(ME_URL)
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["email"], self.user.email)
        self.assertEqual(res.data["first_name"], self.user.first_name)

    def test_update_profile_success(self):
        payload = {"first_name": "Robert", "password": "NewPassword456"}
        res = self.client.patch(ME_URL, payload)

        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, "Robert")
        self.assertTrue(self.user.check_password("NewPassword456"))
