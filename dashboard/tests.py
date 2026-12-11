import json
import uuid
from datetime import datetime

from django.contrib.auth import get_user_model
from django.test import Client, TestCase

from .models import BoardItem, CalendarEvent


class BoardApiTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="wg-member",
        )
        self.client.force_login(self.user)

    def post_json(self, path, data):
        return self.client.post(path, data=json.dumps(data), content_type="application/json")

    def test_api_rejects_invalid_kind_and_oversized_titles(self):
        invalid_kind = self.post_json("/api/items/", {"kind": "execute", "title": "Nope"})
        oversized_title = self.post_json(
            "/api/items/",
            {"kind": "shopping", "title": "x" * 181},
        )

        self.assertEqual(invalid_kind.status_code, 400)
        self.assertEqual(oversized_title.status_code, 400)
        self.assertEqual(BoardItem.objects.count(), 0)

    def test_create_with_client_id_is_idempotent(self):
        client_id = str(uuid.uuid4())
        payload = {"kind": "shopping", "title": "Brot", "client_id": client_id}

        first = self.post_json("/api/items/", payload)
        retry = self.post_json("/api/items/", payload)

        self.assertEqual(first.status_code, 201)
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(first.json()["item"]["id"], retry.json()["item"]["id"])
        self.assertEqual(retry.json()["item"]["client_id"], client_id)
        self.assertEqual(BoardItem.objects.count(), 1)

    def test_client_id_cannot_be_reused_for_different_item(self):
        client_id = str(uuid.uuid4())
        self.post_json("/api/items/", {"kind": "shopping", "title": "Brot", "client_id": client_id})

        conflict = self.post_json("/api/items/", {"kind": "shopping", "title": "Milch", "client_id": client_id})

        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json(), {"error": "client_id_conflict"})
        self.assertEqual(BoardItem.objects.count(), 1)

    def test_create_rejects_invalid_client_id(self):
        response = self.post_json("/api/items/", {
            "kind": "shopping",
            "title": "Brot",
            "client_id": "not-a-uuid",
        })

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"error": "invalid_client_id"})

    def test_shopping_suggestion_starts_unapproved_and_open(self):
        response = self.post_json("/api/items/", {
            "kind": "shopping",
            "title": "Hafermilch",
            "is_suggestion": True,
        })

        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json()["item"]["is_suggestion"])
        self.assertFalse(response.json()["item"]["approved"])
        self.assertFalse(response.json()["item"]["completed"])

    def test_standalone_lists_require_login_but_offline_shell_is_public(self):
        shopping = self.client.get("/lists/shopping/")
        todo = self.client.get("/lists/todo/")
        movies = self.client.get("/lists/movie/")
        bucket = self.client.get("/lists/bucket/")
        personal_todo = self.client.get("/lists/personal/todo/")
        self.assertEqual(shopping.status_code, 200)
        self.assertEqual(todo.status_code, 200)
        self.assertEqual(movies.status_code, 200)
        self.assertEqual(bucket.status_code, 200)
        self.assertEqual(personal_todo.status_code, 200)
        self.assertEqual(shopping["Cache-Control"], "private, no-store")
        self.assertEqual(todo["Cache-Control"], "private, no-store")
        self.assertEqual(self.client.get("/lists/unknown/").status_code, 404)
        self.client.logout()

        self.assertEqual(self.client.get("/lists/shopping/").status_code, 302)
        self.assertEqual(self.client.get("/offline/").status_code, 200)

    def test_service_worker_is_public_and_skips_api_responses(self):
        response = self.client.get("/service-worker.js")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Service-Worker-Allowed"], "/")
        self.assertEqual(response["Cache-Control"], "no-cache")
        self.assertIn('url.pathname.startsWith("/api/")', response.content.decode())

    def test_item_updates_require_current_version(self):
        item = BoardItem.objects.create(kind="shopping", title="Kaffee")

        updated = self.client.patch(
            f"/api/items/{item.pk}/",
            data=json.dumps({"expected_version": 1, "completed": True}),
            content_type="application/json",
        )
        stale = self.client.patch(
            f"/api/items/{item.pk}/",
            data=json.dumps({"expected_version": 1, "completed": False}),
            content_type="application/json",
        )

        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()["item"]["version"], 2)
        self.assertEqual(stale.status_code, 409)
        self.assertTrue(stale.json()["item"]["completed"])

    def test_personal_items_are_isolated_between_users(self):
        other_user = get_user_model().objects.create_user(
            username="other-member",
        )
        item = BoardItem.objects.create(
            kind="todo",
            title="Privat",
            scope=BoardItem.Scope.PERSONAL,
            owner=other_user,
        )

        response = self.client.patch(
            f"/api/items/{item.pk}/",
            data=json.dumps({"expected_version": 1, "completed": True}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 404)
        item.refresh_from_db()
        self.assertFalse(item.completed)

    def test_personal_list_filter_returns_only_the_current_users_items(self):
        other_user = get_user_model().objects.create_user(username="other-list-owner")
        own_item = BoardItem.objects.create(
            kind="todo",
            title="Mein Eintrag",
            scope=BoardItem.Scope.PERSONAL,
            owner=self.user,
        )
        BoardItem.objects.create(
            kind="todo",
            title="Fremder Eintrag",
            scope=BoardItem.Scope.PERSONAL,
            owner=other_user,
        )

        response = self.client.get("/api/items/?kind=todo&scope=personal")

        self.assertEqual(response.status_code, 200)
        self.assertEqual([item["id"] for item in response.json()["items"]], [own_item.pk])
        self.assertEqual(self.client.get("/api/items/?kind=todo&scope=unknown").status_code, 400)

    def test_personal_item_creation_assigns_current_user_as_owner(self):
        response = self.post_json("/api/items/", {
            "kind": "todo",
            "title": "Privater Termin",
            "scope": "personal",
        })

        self.assertEqual(response.status_code, 201)
        item = BoardItem.objects.get(pk=response.json()["item"]["id"])
        self.assertEqual(item.scope, BoardItem.Scope.PERSONAL)
        self.assertEqual(item.owner_id, self.user.pk)

    def test_suggested_purchase_requires_approval_before_completion(self):
        item = BoardItem.objects.create(
            kind="shopping",
            title="Hafermilch",
            is_suggestion=True,
            approved=False,
        )

        rejected = self.client.patch(
            f"/api/items/{item.pk}/",
            data=json.dumps({"expected_version": 1, "completed": True}),
            content_type="application/json",
        )
        approved = self.client.patch(
            f"/api/items/{item.pk}/",
            data=json.dumps({"expected_version": 1, "approved": True}),
            content_type="application/json",
        )
        completed = self.client.patch(
            f"/api/items/{item.pk}/",
            data=json.dumps({"expected_version": 2, "completed": True}),
            content_type="application/json",
        )

        self.assertEqual(rejected.status_code, 400)
        self.assertEqual(approved.status_code, 200)
        self.assertEqual(completed.status_code, 200)
        self.assertTrue(completed.json()["item"]["completed"])

    def test_unauthenticated_api_requests_return_json_401(self):
        self.client.logout()

        response = self.client.get("/api/items/?kind=shopping")

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), {"error": "authentication_required"})
        self.assertEqual(response["Cache-Control"], "no-store")

    def test_calendar_events_can_be_filtered_by_date(self):
        matching = CalendarEvent.objects.create(
            title="WG-Abend",
            starts_at=datetime.fromisoformat("2025-06-15T17:00:00+00:00"),
        )
        CalendarEvent.objects.create(
            title="Anderer Tag",
            starts_at=datetime.fromisoformat("2025-06-16T17:00:00+00:00"),
        )

        response = self.client.get("/api/events/?date=2025-06-15")

        self.assertEqual(response.status_code, 200)
        self.assertEqual([event["id"] for event in response.json()["events"]], [matching.pk])

    def test_calendar_events_reject_invalid_date_filter(self):
        response = self.client.get("/api/events/?date=not-a-date")

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"error": "invalid_date"})

    def test_mutations_require_csrf_token(self):
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.user)

        response = csrf_client.post(
            "/api/items/",
            data=json.dumps({"kind": "shopping", "title": "Brot"}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 403)
