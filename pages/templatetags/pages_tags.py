import logging
from typing import Literal, TypeAlias, cast

from django.conf import settings
from django.template import Library
from django.utils.safestring import mark_safe
from django.utils.translation import get_language
from django.utils.translation import gettext as _

from ..models import FlatPage
from tenants.scoping import current_or_default_tenant, tenant_context

PageTree: TypeAlias = dict[str, "FlatPage | PageTree"]

register = Library()
logger = logging.getLogger(__name__)


def build_pages_tree(
  include_predefined=False,
  prefix=None,
  include_or_exclude_prefix: Literal["include", "exclude"] = "include",
):
  """
  Based on given flat pages list filters by:
   * include_predefined flag to filter or not predefined pages
   * "url starting with prefix" if prefix provided and include_or_exclude_prefix is "include",
   * "url not starting with prefix" if prefix provided and include_or_exclude_prefix is "exclude",
  creates a nested tree structure based on their URLs.

  Returns:
    dict: A dictionary containing the nested tree structure of the flat pages. The dictionary leaves are
    the urls of the flat pages.
  """
  filter = {}
  if not include_predefined:
    filter["predefined"] = False
  if prefix and include_or_exclude_prefix == "include":
    filter["url__istartswith"] = prefix
  # print('filter:', filter)
  # anonymous requests are unscoped by design (allauth): scope the lookup to
  # the default tenant so the menu never lists another family's pages
  with tenant_context(current_or_default_tenant()):
    # pages.FlatPage is multi-table-inherited, so it does not inherit Django
    # FlatPage's Meta.ordering and the tree keeps queryset order: without an
    # explicit order PostgreSQL returns siblings in arbitrary order.
    pages = (FlatPage.objects.filter(**filter) if filter else FlatPage.objects.all()).order_by("url")
    if prefix and include_or_exclude_prefix == "exclude":
      pages = pages.exclude(url__istartswith=prefix)
    page_list = list(pages)  # evaluate now: iterated after the scope block

  page_tree: PageTree = {}
  last_tree = None
  start = len(prefix) if prefix else 0
  for page in page_list:
    trc = ""
    url = page.url[start:-1]
    logger.debug(f"{trc}url: {url}")
    tree_level: PageTree = page_tree
    for level in url.split("/"):
      trc += "\t"
      if level == "":
        continue
      logger.debug(f"{trc}level: {level}")
      if level not in tree_level:
        logger.debug(f"{trc}is not in tree_level")
        last_tree = tree_level
        tree_level[level] = {}
      tree_level = cast(PageTree, tree_level[level])
      logger.debug(f"{trc}tree for level: {level} is {last_tree}\n{trc}full tree {page_tree}")
    if last_tree is not None:
      del last_tree[level]
      last_tree[page.title] = page

    logger.debug(f"tree for url: {page.url} is {page_tree}")
  logger.debug(f"final tree: {page_tree}")
  return page_tree


@register.inclusion_tag("pages/menu_pages.html")
def pages_menu(page_tree=None):
  """
  Creates a nested tree structure from all flat pages that start with the menu page URL prefix
  and pass it to the "pages/menu_pages.html" template for rendering.
  Accepts an already-built tree so the navbar can reuse pages_menu_tree.
  """
  if page_tree is None:
    page_tree = build_pages_tree(prefix=settings.MENU_PAGE_URL_PREFIX)
  return {"page_tree": page_tree}


@register.simple_tag
def pages_menu_tree():
  """Same tree as pages_menu, for templates that render the dropdown themselves (navbar brand)."""
  return build_pages_tree(prefix=settings.MENU_PAGE_URL_PREFIX)


@register.inclusion_tag("pages/page_subtree.html", takes_context=True)
def pages_tree(context):
  """
  Creates a nested tree structure from all flat pages and pass it to the
  "pages/page_tree.html" template for rendering.

  Predefined/private pages are included for platform superusers and tenant
  admins (resolved from the context user; template tag calls cannot take
  boolean `or` expressions, so the privilege check lives here).
  """
  user = context.get("user")
  is_privileged = bool(
    user is not None
    and getattr(user, "is_authenticated", False)
    and (getattr(user, "is_superuser", False) or getattr(user, "is_tenant_admin", False))
  )
  publish_tree = build_pages_tree(include_predefined=is_privileged, prefix=settings.MENU_PAGE_URL_PREFIX)
  private_tree = build_pages_tree(include_predefined=is_privileged, prefix=settings.PRIVATE_PAGE_URL_PREFIX)
  tree = {_("Public"): publish_tree, _("Private"): private_tree}
  return {"page_tree": tree, "superuser": is_privileged}


@register.filter
def make_dict(key, value):
  """used in recursive calls of page_subtree.html to transform tuples
  (key, value) returned by dict.items into {key: value} as page_subtree
  can onky deal with dicts.
  """
  return {key: value}


@register.simple_tag
def include_page(url):
  """
  Renders a page based on the provided URL.
  Retrieves the FlatPage object corresponding to the URL and returns its content marked safe
  if found, else raises an error indicating the page was not found in the database.
  Args:
    url (str): The URL of the page to include.

  Returns:
    html: a safe html piece with the content of the page

  Raises:
    Http404: if the page was not found in the database
  """
  # don't use get_object_or_404 here otherwise, there is no mean to get out of the trap
  # anonymous requests are unscoped by design (allauth): scope the lookups to
  # the default tenant so we never serve another family's copy of the page
  with tenant_context(current_or_default_tenant()):
    page = FlatPage.objects.filter(url=url).first()
    if page is None:
      pages = FlatPage.objects.filter(url__iexact=url)
      count = pages.count()
      match count:
        case 0:
          # page not found for the current language, try the default language (ie en)
          # print("page not found for language", get_language(), "try default language")
          new_url = url.replace(f"/{get_language()}/", "/en/")
          if new_url != url:
            return include_page(new_url)
          else:
            raise ValueError(f"page not found for url={url}")
        case 1:
          page = pages.first()
          logger.info(f"searched for page with url={url}, found {page.url}")
        case _:
          page = pages.first()
          matches = ", ".join([p.url for p in pages])
          logger.warning(f"searched for page with url={url}, found {count} almost matching pages: {matches}, using {page.url}")
  return mark_safe(page.content)  # nosec


@register.inclusion_tag("pages/link_pages_starting_with.html")
def link_pages_starting_with(url_prefix, icon):
  # don't use get_object_or_404 here otherwise, there is no mean to get out of the trap
  with tenant_context(current_or_default_tenant()):
    # list() now: the inclusion template renders later, outside the scope
    pages = list(FlatPage.objects.filter(url__istartswith=url_prefix))
  return {"pages": pages, "icon": icon}


@register.simple_tag
def get_flatpages(prefix=None):
  """Scoped replacement for django.contrib.flatpages' ``get_flatpages`` tag.

  The stock tag queries the global ``django_flatpage`` table; this one
  resolves pages through the tenant-scoped manager. Same call shape:
  ``{% get_flatpages <prefix> as pages %}`` (prefix optional).
  """
  with tenant_context(current_or_default_tenant()):
    pages = FlatPage.objects.all().prefetch_related("sites")
    if prefix:
      pages = pages.filter(url__istartswith=prefix)
    return list(pages)  # evaluate now: the caller loops after the scope block
