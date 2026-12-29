"""Export one tenant's data as a portable snapshot archive.

The snapshot is a ``.tar.gz`` containing:

* ``manifest.json`` — tables, tenant flag and file columns to restore;
* ``data/<table>.csv`` — one CSV per table, as PostgreSQL ``COPY`` writes it;
* ``media/<path>`` — the tenant's media files, read from the configured
  storage; the shared ``public/`` tree is excluded except the tenant logo.

Rows are exported with the source database's real primary and foreign keys;
the tenant column is kept as-is (the loader replaces it with the target tenant
id). An importer reloading the archive beside other tenants re-bases ids
against the target database.
"""

import csv
import json
import os
import posixpath
import shutil
import tarfile
import tempfile
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.core.exceptions import FieldDoesNotExist
from django.core.files.storage import default_storage
from django.core.management.base import CommandError
from django.db import connection

from .models import Tenant
from .scoping import tenant_context

# Tenant configuration, exports and billing are never part of a snapshot.
EXCLUDED_TABLES = {"tenants_tenantsettings", "tenants_tenantexport", "saas_tenantsubscription"}
FILE_FIELD_TYPES = ("FileField", "ImageField")


def tenant_models():
  """Every model with a direct tenant FK, minus the excluded tables."""
  for model in apps.get_models():
    try:
      field = model._meta.get_field("tenant")
    except FieldDoesNotExist:
      continue
    if field.is_relation and field.related_model is Tenant and model._meta.db_table not in EXCLUDED_TABLES:
      yield model


def _media_files(tenant: Tenant):
  """Yield ``(storage name, archive name)`` for the tenant's media files.

  In multi-tenant mode media live under ``<slug>/``; the tenant's own
  ``exports/`` folder is skipped so export archives never embed themselves.
  The tenant's public logo (``public/logos/<slug>.*``) is included too.
  """
  prefix = tenant.slug if settings.MULTI_TENANT_ENABLED else ""
  for name in _walk(default_storage, prefix, skip={"exports"} if prefix else set()):
    arcname = name[len(prefix) + 1 :] if prefix and name.startswith(prefix + "/") else name
    yield name, f"media/{arcname}"
  for name in _walk(default_storage, "public/logos"):
    # exact stem match: tenant "smith" must not pick up "smith-cousins.png"
    if os.path.splitext(os.path.basename(name))[0] == tenant.slug:
      yield name, f"media/{name}"


def _walk(storage, prefix: str, skip: set[str] | None = None):
  skip = skip or set()
  try:
    dirs, files = storage.listdir(prefix)
  except (FileNotFoundError, NotImplementedError):
    return
  for filename in files:
    yield posixpath.join(prefix, filename) if prefix else filename
  for dirname in dirs:
    if dirname in skip:
      continue
    yield from _walk(storage, posixpath.join(prefix, dirname) if prefix else dirname)


class TenantSnapshotExporter:
  """Build a portable snapshot of one tenant's rows and media."""

  def __init__(self, tenant: Tenant):
    self.tenant = tenant
    self.tables: dict[str, dict] = {}

  def export(self, out: Path, media: Path | None = None) -> dict[str, int]:
    tables = self._collect_tables()
    out = Path(out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="cmm-snapshot-") as tmp:
      work = Path(tmp)
      rows = self._export_rows(tables, work / "data")
      manifest = {
        "version": 1,
        "source_tenant": self.tenant.slug,
        "tables": [self._manifest_entry(name, meta) for name, meta in tables.items()],
      }
      (work / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
      if media is not None:
        self._add_media(Path(media).resolve(), work / "media")
      else:
        self._collect_media(work / "media")
      self._write_bundle(out, work)
    return rows

  def _manifest_entry(self, name: str, meta: dict) -> dict:
    entry = {
      "name": name,
      "tenant": meta["tenant"],
      "kind": meta["kind"],
      "file_columns": meta["file_columns"],
      "pk": meta.get("pk"),
    }
    if meta["kind"] == "parent":
      entry["parent_child"] = meta["child"]
      entry["parent_link"] = meta["link"]
    if meta.get("tenant_parent"):
      entry["tenant_parent"] = meta["tenant_parent"]
      entry["tenant_parent_pk"] = meta["tenant_parent_pk"]
    return entry

  def _collect_tables(self) -> dict[str, dict]:
    """Table metadata: tenant tables, M2M through tables and non-tenant parents."""
    tables: dict[str, dict] = {}
    tenant_columns = self._tables_with_tenant_column()
    for model in tenant_models():
      table = model._meta.db_table
      pk = model._meta.pk.column if model._meta.pk else None
      parent = None
      if table in tenant_columns:
        where = ("tenant_id = %s", [self.tenant.pk])
      else:
        # MTI child: the tenant FK lives on the parent table, rows are its children.
        parent = next((p for p in model._meta.get_parent_list() if p._meta.db_table in tenant_columns), None)
        if parent is None:
          raise CommandError(f"Cannot scope tenant rows of {table}: no tenant column on it or its parents")
        where = (
          f'"{pk}" IN (SELECT "{parent._meta.pk.column}" FROM "{parent._meta.db_table}" '  # nosec B608
          f"WHERE tenant_id = %s)",
          [self.tenant.pk],
        )
      tables[table] = {
        "tenant": table in tenant_columns,
        "kind": "tenant",
        "file_columns": [f.column for f in model._meta.concrete_fields if f.get_internal_type() in FILE_FIELD_TYPES],
        "filter": where,
        "pk": pk,
      }
      if parent is not None:
        tables[table]["tenant_parent"] = parent._meta.db_table
        tables[table]["tenant_parent_pk"] = parent._meta.pk.column
      for field in model._meta.many_to_many:
        through = field.remote_field.through
        if through is None:
          continue
        through_table = through._meta.db_table
        if through_table in EXCLUDED_TABLES or through_table in tables:
          continue
        tables[through_table] = {
          "tenant": False,
          "kind": "through",
          "file_columns": [],
          "pk": through._meta.pk.column if through._meta.pk else None,
        }
      # Multi-table inheritance over a non-tenant model (pages.FlatPage over flatpages.FlatPage)
      for parent, link in model._meta.parents.items():
        if parent is None or parent._meta.abstract or parent._meta.db_table in tables:
          continue
        tables[parent._meta.db_table] = {
          "tenant": False,
          "kind": "parent",
          "file_columns": [],
          "pk": parent._meta.pk.column,
          "filter": (
            f'"{parent._meta.pk.column}" IN (SELECT "{link.column}" '  # nosec B608
            f'FROM "{model._meta.db_table}" WHERE tenant_id = %s)',
            [self.tenant.pk],
          ),
          "child": model._meta.db_table,
          "link": link.column,
        }
    self._add_through_filters(tables)
    self.tables = tables
    return tables

  def _tables_with_tenant_column(self) -> set[str]:
    with connection.cursor() as cursor:
      cursor.execute(
        "SELECT table_name FROM information_schema.columns WHERE table_schema = 'public' AND column_name = 'tenant_id'"
      )
      return {row[0] for row in cursor.fetchall()}

  def _add_through_filters(self, tables: dict[str, dict]) -> None:
    """Scope M2M through rows to rows whose tenant-side foreign keys are the tenant's."""
    linked = {name for name, meta in tables.items() if meta["kind"] in ("tenant", "parent")}
    fks = self._foreign_keys()
    for name, meta in tables.items():
      if meta["kind"] != "through":
        continue
      clauses, params = [], []
      for src_col, dst_table, dst_col in fks.get(name, []):
        if dst_table not in linked:
          continue
        dst_filter, dst_params = tables[dst_table]["filter"]
        clauses.append(f'"{src_col}" IN (SELECT "{dst_col}" FROM "{dst_table}" WHERE {dst_filter})')  # nosec B608
        params.extend(dst_params)
      meta["filter"] = (" AND ".join(clauses) if clauses else "TRUE", params)

  def _foreign_keys(self) -> dict[str, list[tuple[str, str, str]]]:
    """``{table: [(column, referenced_table, referenced_column)]}`` for single-column FKs."""
    sql = """
      SELECT src.relname, sa.attname, dst.relname, da.attname
      FROM pg_constraint c
      JOIN pg_class src ON src.oid = c.conrelid
      JOIN pg_class dst ON dst.oid = c.confrelid
      JOIN pg_attribute sa ON sa.attrelid = c.conrelid AND sa.attnum = c.conkey[1]
      JOIN pg_attribute da ON da.attrelid = c.confrelid AND da.attnum = c.confkey[1]
      WHERE c.contype = 'f' AND array_length(c.conkey, 1) = 1 AND array_length(c.confkey, 1) = 1
    """
    result: dict[str, list[tuple[str, str, str]]] = {}
    with connection.cursor() as cursor:
      cursor.execute(sql)
      for src, col, dst, dst_col in cursor.fetchall():
        result.setdefault(src, []).append((col, dst, dst_col))
    return result

  def _export_rows(self, tables: dict[str, dict], data_dir: Path) -> dict[str, int]:
    data_dir.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    # Raw COPY bypasses the ORM: scope the RLS session to the source tenant so
    # strict tables (galleries, troves, ...) are visible under the runtime role.
    with tenant_context(self.tenant), connection.cursor() as cursor:
      for name, meta in tables.items():
        where, params = meta["filter"]
        path = data_dir / f"{name}.csv"
        sql = f'COPY (SELECT * FROM "{name}" WHERE {where}) TO STDOUT WITH (FORMAT csv, HEADER true)'  # nosec B608
        # Django's CursorWrapper.copy() does not forward params; use the driver cursor.
        with cursor.cursor.copy(sql, params) as copy, open(path, "wb") as handle:
          for chunk in copy:
            handle.write(chunk)
        counts[name] = self._count_csv(path)
    return counts

  def _count_csv(self, path: Path) -> int:
    with open(path, newline="", encoding="utf-8") as handle:
      return max(sum(1 for _ in csv.reader(handle)) - 1, 0)

  def _add_media(self, archive: Path, media_dir: Path) -> None:
    if not archive.is_file():
      raise CommandError(f"Media archive not found: {archive}")
    media_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive) as tar:
      for member in tar:
        if not member.isfile():
          continue
        name = member.name[2:] if member.name.startswith("./") else member.name
        if not name.startswith("media/") or name.startswith("media/public/"):
          continue
        rel = name[len("media/") :]
        if not rel or rel.startswith("/") or ".." in Path(rel).parts:
          raise CommandError(f"Unsafe path in media archive: {member.name}")
        target = media_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        source = tar.extractfile(member)
        if source is not None:
          with source, open(target, "wb") as dest:
            dest.write(source.read())

  def _collect_media(self, media_dir: Path) -> None:
    """Copy every file of the tenant's storage prefix (avatars, galleries, troves, ads...)."""
    seen: set[str] = set()
    for name, arcname in _media_files(self.tenant):
      rel = arcname[len("media/") :]
      if not rel or rel.startswith("/") or ".." in Path(rel).parts:
        raise CommandError(f"Unsafe media path: {name}")
      if rel.startswith("exports/"):
        continue  # the tenant's own export archives are never part of the snapshot
      if rel.startswith("public/") and not self._is_tenant_logo(rel, self.tenant.slug):
        continue  # shared public files are not part of the snapshot
      if rel in seen:
        continue
      seen.add(rel)
      target = media_dir / rel
      target.parent.mkdir(parents=True, exist_ok=True)
      with default_storage.open(name, "rb") as source, open(target, "wb") as dest:
        shutil.copyfileobj(source, dest)

  @staticmethod
  def _is_tenant_logo(rel: str, slug: str) -> bool:
    parts = rel.split("/")
    return len(parts) == 3 and parts[:2] == ["public", "logos"] and Path(parts[2]).stem == slug

  def _write_bundle(self, out: Path, work: Path) -> None:
    with tarfile.open(out, "w:gz") as tar:
      for path in sorted(work.rglob("*")):
        if path.is_file():
          tar.add(path, arcname=str(path.relative_to(work)))
