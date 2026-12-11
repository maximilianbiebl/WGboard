import json
import uuid
from datetime import date, datetime
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from .models import BoardItem, CalendarEvent

MAX_JSON_BODY = 8_192
LIST_PRESENTATION = {
    BoardItem.Kind.SHOPPING: ("Einkaufsliste", "Was brauchen wir?"),
    BoardItem.Kind.TODO: ("To-do-Liste", "Neue Aufgabe..."),
    BoardItem.Kind.MOVIE: ("Filmliste", "Welchen Film wollen wir sehen?"),
    BoardItem.Kind.BUCKET: ("Bucket List", "Was möchten wir gemeinsam erleben?"),
}


def api_login_required(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            response = JsonResponse({"error": "authentication_required"}, status=401)
        else:
            response = view(request, *args, **kwargs)
        response["Cache-Control"] = "no-store"
        return response

    return wrapped


def parse_json(request):
    if request.content_type != "application/json" or len(request.body) > MAX_JSON_BODY:
        return None
    try:
        value = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    return value if isinstance(value, dict) else None


def visible_items(user, kind=None):
    query = BoardItem.objects.filter(Q(scope=BoardItem.Scope.SHARED) | Q(scope=BoardItem.Scope.PERSONAL, owner=user))
    if kind:
        query = query.filter(kind=kind)
    return query


def item_json(item):
    return {
        "id": item.pk,
        "kind": item.kind,
        "title": item.title,
        "scope": item.scope,
        "client_id": str(item.client_id) if item.client_id else None,
        "is_suggestion": item.is_suggestion,
        "approved": item.approved,
        "completed": item.completed,
        "version": item.version,
        "updated_at": item.updated_at.isoformat(),
    }


@login_required
def dashboard(request):
    response = render(request, "dashboard.html")
    response["Cache-Control"] = "private, no-store"
    return response


@login_required
def standalone_list(request, kind, scope=BoardItem.Scope.SHARED):
    presentation = LIST_PRESENTATION.get(kind)
    if not presentation or scope not in BoardItem.Scope.values:
        raise Http404
    response = render(
        request,
        "standalone_list.html",
        {
            "list_kind": kind,
            "list_title": presentation[0],
            "list_placeholder": presentation[1],
            "list_scope": scope,
            "scope_label": "Meine Liste" if scope == BoardItem.Scope.PERSONAL else "WG-Liste",
        },
    )
    response["Cache-Control"] = "private, no-store"
    return response


def offline_shell(request):
    return render(request, "offline.html")


def service_worker(request):
    response = HttpResponse(render_to_string("service-worker.js"), content_type="application/javascript")
    response["Service-Worker-Allowed"] = "/"
    response["Cache-Control"] = "no-cache"
    return response


@require_http_methods(["GET", "POST"])
@api_login_required
def items(request):
    if request.method == "GET":
        kind = request.GET.get("kind", "")
        if kind not in BoardItem.Kind.values:
            return JsonResponse({"error": "invalid_kind"}, status=400)
        scope = request.GET.get("scope")
        if scope is not None and scope not in BoardItem.Scope.values:
            return JsonResponse({"error": "invalid_scope"}, status=400)
        query = visible_items(request.user, kind)
        if scope:
            query = query.filter(scope=scope)
        data = [item_json(item) for item in query]
        return JsonResponse({"items": data})

    data = parse_json(request)
    if data is None or set(data) - {"kind", "title", "scope", "is_suggestion", "client_id"}:
        return JsonResponse({"error": "invalid_request"}, status=400)
    kind = data.get("kind")
    title = data.get("title")
    scope = data.get("scope", BoardItem.Scope.SHARED)
    if (
        kind not in BoardItem.Kind.values
        or not isinstance(title, str)
        or not 1 <= len(title.strip()) <= 180
        or scope not in BoardItem.Scope.values
        or not isinstance(data.get("is_suggestion", False), bool)
    ):
        return JsonResponse({"error": "invalid_item"}, status=400)
    if kind != BoardItem.Kind.SHOPPING and data.get("is_suggestion", False):
        return JsonResponse({"error": "suggestions_are_for_shopping_only"}, status=400)
    raw_client_id = data.get("client_id")
    if raw_client_id is None:
        client_id = uuid.uuid4()
    elif isinstance(raw_client_id, str):
        try:
            client_id = uuid.UUID(raw_client_id)
        except ValueError:
            return JsonResponse({"error": "invalid_client_id"}, status=400)
    else:
        return JsonResponse({"error": "invalid_client_id"}, status=400)
    if scope == BoardItem.Scope.PERSONAL:
        owner = request.user
    else:
        owner = None
    item_fields = {
        "kind": kind,
        "title": title.strip(),
        "scope": scope,
        "owner": owner,
        "is_suggestion": data.get("is_suggestion", False),
        "approved": not data.get("is_suggestion", False),
    }

    def matching_item(item):
        return (
            item.kind == item_fields["kind"]
            and item.title == item_fields["title"]
            and item.scope == item_fields["scope"]
            and item.owner_id == (owner.pk if owner else None)
            and item.is_suggestion == item_fields["is_suggestion"]
        )

    existing = BoardItem.objects.filter(client_id=client_id).first()
    if existing:
        if not matching_item(existing):
            return JsonResponse({"error": "client_id_conflict"}, status=409)
        return JsonResponse({"item": item_json(existing)}, status=200)
    try:
        item = BoardItem.objects.create(client_id=client_id, **item_fields)
    except IntegrityError:
        existing = BoardItem.objects.filter(client_id=client_id).first()
        if not existing:
            raise
        if not matching_item(existing):
            return JsonResponse({"error": "client_id_conflict"}, status=409)
        return JsonResponse({"item": item_json(existing)}, status=200)
    return JsonResponse({"item": item_json(item)}, status=201)


@require_http_methods(["PATCH", "DELETE"])
@api_login_required
def item_detail(request, item_id):
    data = parse_json(request)
    if data is None or set(data) - {"expected_version", "completed", "approved", "title"}:
        return JsonResponse({"error": "invalid_request"}, status=400)
    expected_version = data.get("expected_version")
    if not isinstance(expected_version, int) or isinstance(expected_version, bool) or expected_version < 1:
        return JsonResponse({"error": "expected_version_required"}, status=400)

    with transaction.atomic():
        try:
            item = visible_items(request.user).select_for_update().get(pk=item_id)
        except BoardItem.DoesNotExist:
            return JsonResponse({"error": "not_found"}, status=404)
        if item.version != expected_version:
            return JsonResponse({"error": "version_conflict", "item": item_json(item)}, status=409)
        if request.method == "DELETE":
            item.delete()
            return JsonResponse({"deleted": True})

        updates = {}
        for field in ("completed", "approved"):
            if field in data:
                if not isinstance(data[field], bool):
                    return JsonResponse({"error": f"invalid_{field}"}, status=400)
                if field == "completed" and data[field] and item.is_suggestion and not item.approved:
                    return JsonResponse({"error": "suggestion_must_be_approved_first"}, status=400)
                updates[field] = data[field]
        if "title" in data:
            title = data["title"]
            if not isinstance(title, str) or not 1 <= len(title.strip()) <= 180:
                return JsonResponse({"error": "invalid_title"}, status=400)
            updates["title"] = title.strip()
        if not updates:
            return JsonResponse({"error": "no_changes"}, status=400)
        for field, value in updates.items():
            setattr(item, field, value)
        item.version += 1
        item.save(update_fields=[*updates.keys(), "version", "updated_at"])
    return JsonResponse({"item": item_json(item)})


@require_http_methods(["GET", "POST"])
@api_login_required
def events(request):
    if request.method == "GET":
        query = CalendarEvent.objects.filter(
            Q(scope=BoardItem.Scope.SHARED) | Q(scope=BoardItem.Scope.PERSONAL, owner=request.user)
        )
        if "date" in request.GET:
            date_filter = request.GET["date"]
            try:
                event_date = date.fromisoformat(date_filter)
            except ValueError:
                return JsonResponse({"error": "invalid_date"}, status=400)
            if event_date.isoformat() != date_filter:
                return JsonResponse({"error": "invalid_date"}, status=400)
            query = query.filter(starts_at__date=event_date)
        return JsonResponse(
            {
                "events": [
                    {
                        "id": event.pk,
                        "title": event.title,
                        "starts_at": event.starts_at.isoformat(),
                        "scope": event.scope,
                        "source": event.source,
                    }
                    for event in query[:100]
                ]
            }
        )

    data = parse_json(request)
    if data is None or set(data) - {"title", "starts_at", "scope"}:
        return JsonResponse({"error": "invalid_request"}, status=400)
    title = data.get("title")
    starts_at = data.get("starts_at")
    scope = data.get("scope", BoardItem.Scope.SHARED)
    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 180:
        return JsonResponse({"error": "invalid_title"}, status=400)
    if not isinstance(starts_at, str) or scope not in BoardItem.Scope.values:
        return JsonResponse({"error": "invalid_event"}, status=400)
    try:
        parsed_start = datetime.fromisoformat(starts_at.replace("Z", "+00:00"))
    except ValueError:
        return JsonResponse({"error": "invalid_start_time"}, status=400)
    if timezone.is_naive(parsed_start):
        return JsonResponse({"error": "timezone_required"}, status=400)
    event = CalendarEvent.objects.create(
        title=title.strip(),
        starts_at=parsed_start,
        scope=scope,
        owner=request.user if scope == BoardItem.Scope.PERSONAL else None,
    )
    return JsonResponse(
        {
            "event": {
                "id": event.pk,
                "title": event.title,
                "starts_at": event.starts_at.isoformat(),
                "scope": event.scope,
            }
        },
        status=201,
    )
