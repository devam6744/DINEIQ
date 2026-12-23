import json
import urllib.error
from io import BytesIO
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings

from accounts.models import Customer
from menu.models import Category, MenuItem, MenuItemTag, MenuItemTranslation, Tag
from tables.models import TableSession


class _FakeHttpResponse:
    def __init__(self, payload: dict):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class Phase10LlmAssistantTests(TestCase):
    def setUp(self):
        cache.clear()
        self.customer = Customer.objects.create(
            phone_number="9876510101",
            name="Private Guest Name",
            loyalty_points=500,
        )
        cat = Category.objects.create(name="P10 Starters")
        self.veg_spicy = MenuItem.objects.create(
            category=cat, price="190.00", is_available=True, food_type=MenuItem.FoodType.VEG
        )
        MenuItemTranslation.objects.create(
            menu_item=self.veg_spicy,
            language_code="en",
            name="Crispy Paneer Chilli",
            description="Wok tossed spicy cottage cheese",
        )
        self.unavail = MenuItem.objects.create(
            category=cat, price="150.00", is_available=False, food_type=MenuItem.FoodType.VEG
        )
        MenuItemTranslation.objects.create(
            menu_item=self.unavail,
            language_code="en",
            name="Sold Out Paneer Roll",
            description="Unavailable item",
        )
        tag = Tag.objects.create(name="Spicy", section=cat)
        MenuItemTag.objects.create(menu_item=self.veg_spicy, tag=tag)

        TableSession.objects.create(table=None, customer=self.customer, status=TableSession.Status.ACTIVE)

        sess = self.client.session
        sess["customer_id"] = self.customer.pk
        sess.save()

    @override_settings(LLM_ENABLED=False, LLM_API_KEY="", LLM_MODEL="")
    def test_llm_off_uses_keyword_without_external_calls(self):
        with patch("urllib.request.urlopen") as mock_open:
            res = self.client.post(
                "/api/assistant/",
                data={"query": "spicy paneer", "lang": "en"},
                content_type="application/json",
            )
            self.assertEqual(res.status_code, 200)
            mock_open.assert_not_called()
            data = res.json()["data"]
            self.assertEqual(data["source"], "keyword")
            self.assertEqual([i["id"] for i in data["items"]], [self.veg_spicy.pk])

    @override_settings(LLM_ENABLED=True, LLM_API_KEY="test_key_only", LLM_MODEL="gemini-3.5-flash-lite")
    def test_br46_llm_filters_invalid_unavailable_ids_and_sends_no_personal_data(self):
        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["timeout"] = timeout
            captured["body"] = req.data.decode("utf-8")
            return _FakeHttpResponse(
                {
                    "steps": [
                        {
                            "type": "model_output",
                            "content": [
                                {
                                    "type": "text",
                                    "text": json.dumps(
                                        {
                                            "item_ids": [999999, self.unavail.pk, self.veg_spicy.pk],
                                            "reply": "Try Crispy Paneer Chilli for a spicy veg starter.",
                                        }
                                    ),
                                }
                            ],
                        }
                    ]
                }
            )

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            res = self.client.post(
                "/api/assistant/",
                data={"query": "something fiery vegetarian", "lang": "en"},
                content_type="application/json",
            )

        self.assertEqual(res.status_code, 200)
        self.assertEqual(captured["timeout"], 5)
        # Never send personal data (phone number or customer name) to LLM
        self.assertNotIn("9876510101", captured["body"])
        self.assertNotIn("Private Guest Name", captured["body"])

        data = res.json()["data"]
        self.assertEqual(data["source"], "llm")
        # Unknown 999999 & unavailable item dropped cleanly
        self.assertEqual([i["id"] for i in data["items"]], [self.veg_spicy.pk])
        self.assertIn("Crispy Paneer Chilli", data["summary"])

    @override_settings(LLM_ENABLED=True, LLM_API_KEY="test_key_only", LLM_MODEL="gemini-3.5-flash-lite")
    def test_br46_llm_timeout_or_error_falls_back_to_keywords_and_respects_rate_limit(self):
        with patch("urllib.request.urlopen", side_effect=TimeoutError("5s timed out")):
            res = self.client.post(
                "/api/assistant/",
                data={"query": "spicy paneer", "lang": "en"},
                content_type="application/json",
            )
        self.assertEqual(res.status_code, 200)
        data = res.json()["data"]
        self.assertEqual(data["source"], "keyword")
        self.assertEqual([i["id"] for i in data["items"]], [self.veg_spicy.pk])

        # Also check HTTP error fallback
        http_err = urllib.error.HTTPError("https://api.example", 429, "Quota", {}, BytesIO(b""))
        with patch("urllib.request.urlopen", side_effect=http_err):
            res2 = self.client.post(
                "/api/assistant/",
                data={"query": "paneer", "lang": "en"},
                content_type="application/json",
            )
        self.assertEqual(res2.status_code, 200)
        self.assertEqual(res2.json()["data"]["items"][0]["id"], self.veg_spicy.pk)

        # Verify 10/min rate limit applies across queries (we made 2 above, make 8 more then 11th -> 429)
        with patch("urllib.request.urlopen", side_effect=TimeoutError("skip")):
            for _ in range(8):
                self.client.post(
                    "/api/assistant/",
                    data={"query": "paneer", "lang": "en"},
                    content_type="application/json",
                )
            limited = self.client.post(
                "/api/assistant/",
                data={"query": "paneer", "lang": "en"},
                content_type="application/json",
            )
        self.assertEqual(limited.status_code, 429)
