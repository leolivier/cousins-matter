# based on https://stackoverflow.com/questions/17178525/django-how-to-include-a-view-from-within-a-template#56476932
# this view and tag allows including a view into another view. see template/core/base.html as an example
import os
import logging
from django.template import Library, Node, Variable, TemplateSyntaxError
from django.conf import settings
from django.urls import reverse, resolve, NoReverseMatch
from django.utils.html import escape
from django.utils.safestring import mark_safe
from django.utils.translation import get_language
from functools import lru_cache

from core.icons import DJANGO_ICONS
from core.utils import privacy_policy_url as _privacy_policy_url
from core.utils import protected_media_url as _protected_media_url
from tenants.scoping import get_current_tenant

register = Library()
logger = logging.getLogger(__name__)

USER_MANUAL_BASE_URL = "https://cousinsmatter.com"


@register.simple_tag
def user_manual_url(page_anchor="pages--cms"):
  """Build a URL into the public site's features page for the current language.

  The user manual lives in the separate cmm-site repository (Astro/Starlight)
  and is served from ``USER_MANUAL_BASE_URL``. Anchors come from Starlight's
  slugification of the translated section heading in
  ``src/content/docs/<lang>/features.md``, e.g. "Pages / CMS" is #pages--cms in
  en/fr but #páginas--cms in es/pt. Only the languages whose heading differs
  from the default slug are listed here.
  """
  lang = (get_language() or "en").split("-")[0].lower()
  slug = {"es": "páginas--cms", "pt": "páginas--cms", "de": "seiten--cms", "it": "pagine--cms"}.get(lang, page_anchor)
  return f"{USER_MANUAL_BASE_URL}/{lang}/features/#{slug}"


@register.simple_tag
def privacy_policy_url():
  """Platform privacy policy URL for the current language (see ``PRIVACY_URL``)."""
  return _privacy_policy_url()


@register.simple_tag
def normalized_language_code():
  "if language is en-us, return en-US, if lang is en, return en-EN"
  lang = get_language().split("-")
  base_lang = lang[0].lower()
  spec_lang = (lang[1] if len(lang) > 1 else lang[0]).upper()
  return base_lang + "-" + spec_lang


class ViewNode(Node):
  def __init__(self, url_or_view, args, kwargs):
    self.url_or_view = url_or_view
    self.args = args
    self.kwargs = kwargs
    self.init = False

  def _resolve_args(self, context):
    # for an unknown reason, the first time, the args are not resolved
    if self.init:
      resolved_args = self.args
      resolved_kwargs = self.kwargs
    else:
      resolved_args = [] if self.args else None
      for arg in self.args:
        resolved_args.append(Variable(arg).resolve(context))
      resolved_kwargs = {} if self.kwargs else None

      for k, v in self.kwargs.items():
        resolved_kwargs[k] = Variable(v).resolve(context)
      self.init = True
    return resolved_args, resolved_kwargs

  def render(self, context):
    if "request" not in context:
      raise TemplateSyntaxError("No request has been made.")

    url_or_view = Variable(self.url_or_view).resolve(context)
    resolved_args, resolved_kwargs = self._resolve_args(context)
    try:
      view, args, kwargs = resolve(reverse(url_or_view, args=resolved_args, kwargs=resolved_kwargs))
    except NoReverseMatch:
      view, args, kwargs = resolve(url_or_view)

    try:
      if callable(view):
        self.args += args
        self.kwargs.update(**kwargs)
        return view(context["request"], *self.args, **self.kwargs).rendered_content
      raise "%r is not callable" % view
    except Exception:
      if settings.DEBUG:
        raise
    return None


@register.tag(name="get_view")
def get_view(parser, token):
  args, kwargs, tokens = [], {}, token.split_contents()
  if len(tokens) < 2:
    raise TemplateSyntaxError(f"{token.contents.split()[0]} tag requires one or more arguments")

  for t in tokens[2:]:
    kw = t.find("=")
    args.append(t) if kw == -1 else kwargs.update({str(t[:kw]): t[kw + 1 :]})
  # print(kwargs)

  return ViewNode(tokens[1], args, kwargs)


def get_title(title):
  from tenants.settings_overrides import tenant_setting

  return f"{tenant_setting('site_name')} - {title}"


class TitleNode(Node):
  def __init__(self, title, var_name):
    self.title = title
    self.var_name = var_name

  def render(self, context):
    # print("title=", self.title.var, "var_name=", self.var_name)
    var = str(self.title.var)
    title = Variable(var).resolve(context) if self.title.is_var else var
    title = get_title(title)
    if self.var_name:
      context[self.var_name] = title
      # print(f"context[{self.var_name}]={context[self.var_name]}")
      return ""
    return mark_safe(escape(title))  # nosec


@register.tag(name="title")
def do_title(parser, token):
  bits = token.split_contents()
  if len(bits) > 4:
    raise TemplateSyntaxError("'%s' takes at most 3 arguments" % bits[0])
  if len(bits) < 2:
    raise TemplateSyntaxError("'%s' takes at least one argument" % bits[0])
  title = parser.compile_filter(bits[1])
  var_name = None
  if len(bits) > 2:
    if bits[2] != "as":
      raise TemplateSyntaxError("second argument to '%s' must be 'as'" % bits[0])
    var_name = bits[3]

  return TitleNode(title, var_name)


@register.inclusion_tag("core/common/paginate_template.html", takes_context=True)
def paginate(context, page, request=None, no_per_page=False):
  # print("page=", page)
  # takes_context=True so we can propagate csp_nonce (set by the csp context
  # processor) into the inclusion tag's isolated render context; without it the
  # inline <script nonce="{{ csp_nonce }}"> would render an empty nonce.
  return {
    "page_urls": page.page_links,
    "page_range": page.page_range,
    "first_page_url": page.first_page_link,
    "last_page_url": page.last_page_link,
    "prev_page_url": page.page_links[page.number - page.first - 2] if page.has_previous() else None,
    "next_page_url": page.page_links[page.number - page.first] if page.has_next() else None,
    "current_page": page.number,
    "possible_per_pages": page.possible_per_pages,
    "page_size": page.paginator.per_page,
    "num_pages": page.num_pages,
    "no_per_page": no_per_page,
    "request": request or context.get("request"),
    "csp_nonce": context.get("csp_nonce", ""),
  }


@lru_cache()
def find_static_file(url):
  # Extract the path of the static file from its URL
  static_path = url.replace(settings.STATIC_URL, "")
  # get application
  application = static_path.split("/")[0]
  # Builds the full path of the file
  full_path = os.path.join(settings.STATIC_ROOT, static_path)
  # check if the file exists
  if os.path.exists(full_path):
    return full_path
  else:  # if not, try to find it in the application static folder
    full_path = os.path.join(settings.BASE_DIR, application, "static", static_path)
    if os.path.exists(full_path):
      return full_path
    else:
      return None


@register.inclusion_tag("core/common/inline_css.html")
def inline_css(css_url):
  css_path = find_static_file(css_url)
  if css_path is None:
    raise TemplateSyntaxError(f"The file {css_url} does not exist.")
  with open(css_path, "r") as f:
    css = f.read()
  return {"css": css}


@lru_cache()
@register.simple_tag
def icon(name, clazz="icon", aria_hidden=False):
  name = name.lower()
  if name in DJANGO_ICONS:
    name = DJANGO_ICONS[name]
  if clazz != "icon":
    if "icon" not in clazz:
      clazz = "icon " + clazz
  if "is-medium" not in clazz and "is-small" not in clazz:
    clazz += " is-large"
  img = (
    f"<img src='{settings.STATIC_URL}{name}' alt='{name}'>"
    if name.startswith("core/images/")
    else f"<i class='mdi mdi-24px mdi-{name}' aria-hidden='true'></i>"
  )
  return mark_safe(f"""
<span class="{clazz}">
    {img}
</span>""")  # nosec


@lru_cache()
@register.inclusion_tag("core/navbar_item.html")
def navbar_item(url, name, icon):
  return {"url": url, "name": name, "icon": icon}


@register.inclusion_tag("core/navbar_item.html")
def uncached_navbar_item(url, name, icon):
  return {"url": url, "name": name, "icon": icon}


@lru_cache()
@register.inclusion_tag("core/navbar_link.html")
def navbar_link(url, name, icon):
  return {"url": url, "name": name, "icon": icon}


@register.inclusion_tag("core/navbar_link.html")
def uncached_navbar_link(url, name, icon):
  return {"url": url, "name": name, "icon": icon}


@register.filter(name="startswith")
def startswith(text, starts):
  if isinstance(text, str):
    return text.startswith(starts)
  return False


@register.filter
def sanitize(value):
  """Sanitize rich-text HTML for rendering with autoescape off (see core.utils.sanitize_rich_html)."""
  from core.utils import sanitize_rich_html

  return sanitize_rich_html(value or "")


@register.simple_tag(takes_context=True)
def absolute_url(context, relative_url):
  request = context["request"]
  return request.get_absolute_uri(relative_url)


@register.simple_tag
def get_absolute_idx_from_page(page, idx):
  page_num = page.number
  page_size = page.paginator.per_page
  return (page_num - 1) * page_size + idx


@register.filter
def to_range(value: int) -> range:
  """
  Converts a given integer value to a range object.
  """
  return range(value)


# Per-process memo of merged feature flags. Keyed by (tenant pk, global flags
# tuple) so that `override_settings(FEATURES_FLAGS=...)` in tests invalidates
# naturally — a new global dict produces a new key.
_tenant_flags_cache: dict[tuple, dict[str, bool]] = {}


def _feature_flags(tenant) -> dict[str, bool]:
  """Feature flags for ``tenant``: per-tenant overrides over the global defaults."""
  global_flags = dict(getattr(settings, "FEATURES_FLAGS", {}))
  cache_key = (tenant.pk if tenant is not None else None, tuple(sorted(global_flags.items())))
  cached = _tenant_flags_cache.get(cache_key)
  if cached is not None:
    return cached
  flags = dict(global_flags)
  if tenant is not None:
    from tenants.models import TenantSettings

    ts = TenantSettings.objects.filter(tenant=tenant).first()
    if ts is not None and ts.overrides:
      flags.update(ts.overrides)
  _tenant_flags_cache[cache_key] = flags
  return flags


def clear_flags_cache():
  """Drop the memoized feature flags (call after editing TenantSettings.overrides)."""
  _tenant_flags_cache.clear()


@register.filter
def featured(value: str) -> bool:
  """Returns the value of a feature flag, honoring per-tenant overrides.

  The tenant is resolved from the current thread (set by TenantMiddleware);
  template rendering runs on the request thread, so this is correct without
  needing template context (Django filters cannot take context).
  """
  return _feature_flags(get_current_tenant()).get(value, False)


# Language codes that are not country codes, mapped to the country whose flag
# represents them. Languages whose code is already a country code (fr, es, de,
# it, pt) need no entry.
LANGUAGE_FLAGS = {"en": "GB"}


@register.filter
def flag(code: str) -> str:
  """Return the flag emoji for a language code (fr -> 🇫🇷).

  Built from regional indicator symbols, so no image asset is needed. Empty
  string for anything that is not a two-letter code (e.g. a malformed value).
  """
  letters = code.split("-")[0].upper()
  if len(letters) != 2 or not (letters.isascii() and letters.isalpha()):
    return ""
  letters = LANGUAGE_FLAGS.get(letters.lower(), letters)
  return "".join(chr(0x1F1E6 + ord(c) - ord("A")) for c in letters)


@register.filter
def boldify(value: str) -> str:
  txt = escape(value)
  if txt.startswith("**") and txt.endswith("**"):
    return mark_safe("<i>" + txt[2:-2] + "</i>")  # nosec
  return mark_safe(txt)  # nosec


@register.filter
def protected_media_url(value: str) -> str:
  return _protected_media_url(value)


@register.simple_tag
def message_read_status(msg, read_status_map=None):
  """Aggregate read status of a chat message (sender's view), as a lowercase string.

  Returns 'unread', 'partially' or 'read' (or ``None`` for public rooms / unknown message).
  Uses the precomputed ``read_status_map`` when provided (no DB hit, see
  ``chat.views.views_room_common.display_chat_room``); otherwise falls back to the
  message's own ``read_status()``.
  """
  if read_status_map and msg.id in read_status_map:
    return read_status_map.get(msg.id)
  status = msg.read_status()
  return status.value if status else None
