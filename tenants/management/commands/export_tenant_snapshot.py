"""Export any tenant's rows and media as a portable snapshot archive."""

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from tenants.models import Tenant
from tenants.snapshot import TenantSnapshotExporter


class Command(BaseCommand):
  help = "Export a tenant's data and media as a portable snapshot archive."

  def add_arguments(self, parser):
    parser.add_argument(
      "--tenant", default=settings.DEFAULT_TENANT_SLUG, help="Source tenant slug (default: DEFAULT_TENANT_SLUG)."
    )
    parser.add_argument("--out", required=True, help="Destination .tar.gz.")
    parser.add_argument(
      "--media", help="Optional media archive (media/... layout) to use instead of the tenant's storage files."
    )

  def handle(self, *args, **options):
    tenant = Tenant._base_manager.filter(slug=options["tenant"]).first()
    if tenant is None:
      raise CommandError(f"Unknown tenant: {options['tenant']}")

    exporter = TenantSnapshotExporter(tenant)
    out = Path(options["out"]).resolve()
    media = Path(options["media"]).resolve() if options["media"] else None
    rows = exporter.export(out, media=media)
    self.stdout.write(self.style.SUCCESS(f"Wrote {out} ({sum(rows.values())} rows across {len(exporter.tables)} tables)."))
