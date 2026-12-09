import json
from pathlib import Path

from django.conf import settings
from django.contrib.sites.models import Site

from tenants.scoping import tenant_context


from .models import FlatPage

FIXTURE = Path(__file__).parent / "fixtures" / "predefined_flatpages.json"


def seed_tenant_pages(tenant):
  """Seed a tenant with its own copy of the predefined pages.

  Idempotent: existing (tenant, url) pairs are left untouched — UI
  edits win — missing ones are created, so this can re-sync tenants
  that predate newer fixture entries (see
  ``manage.py sync_predefined_pages``).

  Each family gets independent, editable home/about pages: rows are
  copies scoped to ``tenant`` (predefined/updated flags from the
  fixture). The base ``django_flatpage`` table stays global, so the
  same URL may exist once per tenant.
  """
  # The tenant is brand new: callers (post_save signal on Tenant, signup views)
  # run unscoped, where the RLS backstop rejects these writes.
  with tenant_context(tenant):
    with open(FIXTURE) as fixture_file:
      entries = json.load(fixture_file)
    base_by_pk = {entry["pk"]: entry["fields"] for entry in entries if entry["model"] == "flatpages.flatpage"}
    # get_or_create: pages loads before django.contrib.sites, so when seeding
    # fires from the post_migrate re-creation of tenants after a flush, the
    # default site row has not been re-created yet
    site, _ = Site.objects.get_or_create(pk=settings.SITE_ID)
    for entry in entries:
      if entry["model"] != "pages.flatpage":
        continue
      base = base_by_pk[entry["pk"]]
      child = entry["fields"]
      page, created = FlatPage.unscoped.get_or_create(
        tenant=tenant,
        url=base["url"],
        defaults={
          "title": base["title"],
          "content": base["content"],
          "enable_comments": base.get("enable_comments", False),
          "template_name": base.get("template_name", ""),
          "registration_required": base.get("registration_required", False),
          "predefined": child.get("predefined", True),
          "updated": child.get("updated", False),
        },
      )
      if created:
        page.sites.set([site])
    return FlatPage.unscoped.filter(tenant=tenant).count()
