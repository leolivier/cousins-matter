import requests
from datetime import timedelta
from ipware import get_client_ip
from django.conf import settings
from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.core.cache import cache
from django.core.exceptions import FieldDoesNotExist
from django.db.models.signals import post_migrate
from django.db.utils import IntegrityError
from django.dispatch import receiver
from django.utils import timezone
from django_q.tasks import async_task, schedule
from django_q.models import Schedule
from members.models import LoginTrace
import logging

logger = logging.getLogger(__name__)

default_geolocation_data = None

# Shared across processes (Redis in production) so every daphne replica reuses
# the lookup for an IP.
GEOLOCATION_CACHE_TTL = 24 * 60 * 60
# Brief cache of failures so an ipapi outage does not queue a slow task per login.
GEOLOCATION_ERROR_CACHE_TTL = 5 * 60


def _geolocation_error(cache_key, reason):
  result = {"error": True, "reason": reason}
  cache.set(cache_key, result, GEOLOCATION_ERROR_CACHE_TTL)
  return result


@receiver(user_logged_in)
def post_login(sender, user, request, **kwargs):
  client_ip, is_routable = get_client_ip(request)
  if not client_ip and not settings.LOGIN_HISTORY_GEOLOCATION_PLACEHOLDER_IP:
    return
  client_ip = client_ip or settings.LOGIN_HISTORY_GEOLOCATION_PLACEHOLDER_IP  # if set, for tests only
  trace = LoginTrace.objects.create(
    user=user,
    ip=client_ip,
    user_agent=request.META.get("HTTP_USER_AGENT", ""),
  )
  # ipapi is an external HTTP call: keep it off the request thread (sync views
  # serialize on one thread under ASGI). The trace row is created immediately
  # and enriched by the qcluster worker.
  if settings.LOGIN_HISTORY_GEOLOCATION_ENABLED:
    async_task(update_login_trace_geolocation, trace.pk, client_ip, is_routable)


def update_login_trace_geolocation(trace_id, client_ip, is_routable):
  trace = LoginTrace.objects.filter(pk=trace_id).first()
  if trace is None:
    return 0
  result = (
    get_default_geolocation_data()
    if (not client_ip or client_ip == "127.0.0.1")
    else get_geolocation_data(client_ip)
    if is_routable
    else {"error": True, "reason": "Address not routable"}
  )
  assert isinstance(result, dict)  # nosec B101
  mapped_fields = {}
  for key, value in result.items():
    if key in ["user", "ip", "user_agent", "ip_info", "created_at"]:
      continue
    try:
      _ = LoginTrace._meta.get_field(key)
      mapped_fields[key] = value
    except FieldDoesNotExist:
      pass
  return LoginTrace.objects.filter(pk=trace_id).update(ip_info=result, **mapped_fields)


@receiver(user_logged_out)
def post_logout(sender, user, **kwargs):
  last_login = LoginTrace.objects.filter(user=user).order_by("-login_at").first()
  if last_login and not last_login.logout_at:
    last_login.logout_at = timezone.now()
    last_login.save()


def get_geolocation_data(ip: str):
  cache_key = f"login_geo:{ip}"
  cached = cache.get(cache_key)
  if cached is not None:
    return cached
  try:
    response = requests.get(f"https://ipapi.co/{ip}/json/", timeout=settings.LOGIN_HISTORY_GEOLOCATION_TIMEOUT)
    response.raise_for_status()  # Checks if the request was successful
    data = response.json()  # Try to decode the JSON response
    cache.set(cache_key, data, GEOLOCATION_CACHE_TTL)
    return data
  except requests.exceptions.RequestException as e:
    logger.error(f"Error during request: {e}")
    return _geolocation_error(cache_key, f"Error during request: {e}")
  except ValueError as e:
    logger.error(f"Error decoding JSON: {e}")
    return _geolocation_error(cache_key, f"Error decoding JSON: {e}")
  except Exception as e:
    logger.error(f"An error occurred: {e}")
    return _geolocation_error(cache_key, f"An error occurred: {e}")


def get_default_geolocation_data():
  global default_geolocation_data
  if default_geolocation_data is None:
    default_geolocation_data = get_geolocation_data(settings.LOGIN_HISTORY_GEOLOCATION_PLACEHOLDER_IP)
  return default_geolocation_data


def purge_login_traces(days: int):
  "Deletes login traces older than days."
  a_while_ago = timezone.now() - timedelta(days=days)
  # Deletion of logs with a login date prior to LOGIN_HISTORY_PURGE_DAYS days ago
  deleted, _ = LoginTrace.objects.filter(login_at__lt=a_while_ago).delete()
  return deleted


_purge_scheduled = False


# starts the scheduling after the migrations (post_migrate runs once the
# migrated app's tables exist; the global guard keeps it to one Schedule)
@receiver(post_migrate)  # noqa E302
def schedule_purge_login_traces(sender, **kwargs):
  "Schedules the purge_login_traces function to run weekly."
  global _purge_scheduled
  if _purge_scheduled:
    return
  _purge_scheduled = True
  try:
    if not Schedule.objects.filter(name="purge_login_traces").exists():
      schedule(
        "members.trace_login.purge_login_traces",
        settings.LOGIN_HISTORY_PURGE_DAYS,
        schedule_type=Schedule.WEEKLY,
        name="purge_login_traces",
      )
  except IntegrityError as e:
    print(f"Error scheduling purge_login_traces: {e}")
