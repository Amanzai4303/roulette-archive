from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.shortcuts import redirect, render


def _client_ip(request):
    """Extract client IP. Trusts X-Forwarded-For when present (assumes
    the app is behind a trusted proxy in production)."""
    xff = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if xff:
        return xff.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "unknown")


def login_view(request):
    if request.user.is_authenticated:
        return redirect("archive:home")
    error = None
    next_url = request.GET.get("next", "")
    # Only allow internal paths (single leading slash, not //)
    if not next_url or not next_url.startswith("/") or next_url.startswith("//"):
        next_url = "archive:home"

    if request.method == "POST":
        # Rate limit per IP
        ip = _client_ip(request)
        cache_key = f"login_attempts:{ip}"
        attempts = cache.get(cache_key, 0)
        max_attempts = getattr(settings, "LOGIN_MAX_ATTEMPTS", 5)
        window = getattr(settings, "LOGIN_WINDOW_SECONDS", 300)
        if attempts >= max_attempts:
            return render(
                request,
                "login.html",
                {"error": "Too many failed attempts. Try again in a few minutes."},
                status=429,
            )

        username = (request.POST.get("username") or "").strip()
        password = request.POST.get("password") or ""
        user = authenticate(request, username=username, password=password)
        if user is not None:
            cache.delete(cache_key)
            login(request, user)
            return redirect(next_url)

        cache.set(cache_key, attempts + 1, window)
        error = "Invalid username or password."

    return render(request, "login.html", {"error": error})


def logout_view(request):
    logout(request)
    return redirect("archive:login")


@login_required
def home(request):
    return render(request, "home.html")


@login_required
def batch_detail(request, batch_id):
    return render(request, "batch_detail.html", {"batch_id": batch_id})
