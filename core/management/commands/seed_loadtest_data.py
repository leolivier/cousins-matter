from django.core.management.base import BaseCommand, CommandError
from django.utils.text import slugify

from core.loadtest_data import seed_loadtest_data, upgrade_tenant_plan
from tenants.models import RESERVED_TENANT_SLUGS, Tenant
from tenants.services import delete_tenant

DEFAULT_PASSWORD = "LoadTest!2026"  # nosec B105 - load-test accounts only, overridable with --password


class Command(BaseCommand):
  help = (
    "Seed a dedicated load-test tenant with realistic members, galleries, forum, chat, polls, "
    "classified ads, troves and history. On SaaS deployments the tenant is moved to the highest plan first."
  )

  def add_arguments(self, parser):
    parser.add_argument("--tenant", default="loadtest", help="Tenant slug to create (default: loadtest)")
    parser.add_argument("--tenant-name", default="Famille Load Test", help="Tenant display name")
    parser.add_argument("--members", type=int, default=300, help="Number of active members")
    parser.add_argument("--galleries", type=int, default=40, help="Number of galleries (roots + sub-galleries)")
    parser.add_argument("--photos-per-gallery", type=int, default=12, help="Photos per gallery")
    parser.add_argument("--threads", type=int, default=50, help="Forum threads")
    parser.add_argument("--chat-rooms", type=int, default=10, help="Public chat rooms (private = half)")
    parser.add_argument("--messages-per-room", type=int, default=100, help="Messages per chat room")
    parser.add_argument("--polls", type=int, default=20, help="Polls")
    parser.add_argument("--ads", type=int, default=50, help="Classified ads")
    parser.add_argument("--troves", type=int, default=20, help="Troves")
    parser.add_argument("--logins", type=int, default=200, help="LoginTrace rows")
    parser.add_argument("--notifications", type=int, default=200, help="NotificationEvent rows")
    parser.add_argument("--seed", type=int, default=42, help="Random seed for reproducible content")
    parser.add_argument("--password", default=DEFAULT_PASSWORD, help="Password shared by seeded accounts")
    parser.add_argument("--users-file", default="", help="Write email,password CSV for load-test clients")
    parser.add_argument("--reset", action="store_true", help="Delete the existing tenant before seeding")

  def handle(self, *args, **options):
    password = options["password"]
    if not password:
      raise CommandError("--password must not be empty.")
    for name in (
      "members",
      "galleries",
      "photos_per_gallery",
      "threads",
      "chat_rooms",
      "messages_per_room",
      "polls",
      "ads",
      "troves",
      "logins",
      "notifications",
    ):
      if options[name] < 0:
        raise CommandError(f"--{name.replace('_', '-')} must be zero or positive.")
    slug = options["tenant"]
    if slug != slugify(slug) or slug in RESERVED_TENANT_SLUGS:
      raise CommandError(f"Tenant slug {slug!r} is invalid or reserved; pick another --tenant slug.")
    existing = Tenant.objects.filter(slug=slug).first()
    if existing is not None:
      if not options["reset"]:
        raise CommandError(f"Tenant {slug!r} already exists; pass --reset to recreate it.")
      if not existing.is_active:
        pass
      else:
        existing.is_active = False
        existing.save(update_fields=["is_active"])
      delete_tenant(existing)
      self.stdout.write(f"Deleted existing tenant {slug!r}.")
    tenant = Tenant.objects.create(name=options["tenant_name"], slug=slug, is_active=True)
    plan = upgrade_tenant_plan(tenant)
    if plan is not None:
      self.stdout.write(f"SaaS plan set to {plan} (level {plan.level}).")
    self.stdout.write(
      f"Seeding tenant {slug!r} with {options['members']} members, {options['galleries']} galleries "
      f"({options['photos_per_gallery']} photos each)... this can take a few minutes."
    )
    counts = seed_loadtest_data(
      tenant=tenant,
      members=options["members"],
      galleries=options["galleries"],
      photos_per_gallery=options["photos_per_gallery"],
      threads=options["threads"],
      chat_rooms=options["chat_rooms"],
      messages_per_room=options["messages_per_room"],
      polls=options["polls"],
      ads=options["ads"],
      troves=options["troves"],
      logins=options["logins"],
      notifications=options["notifications"],
      seed=options["seed"],
      password=password,
      users_file=options["users_file"] or None,
    )
    summary = ", ".join(f"{value} {key}" for key, value in counts.items())
    self.stdout.write(self.style.SUCCESS(f"Seeded tenant {slug!r}: {summary}."))
    if options["users_file"]:
      self.stdout.write(f"Wrote credentials to {options['users_file']} (password: {password}).")
    else:
      self.stdout.write(f"Shared password: {password}")
