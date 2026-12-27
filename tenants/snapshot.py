"""Export one tenant's data as a portable snapshot archive.

The snapshot is a ``.tar.gz`` containing:

* ``manifest.json`` — tables, tenant flag and file columns to restore;
* ``data/<table>.csv`` — one CSV per table, as PostgreSQL ``COPY`` writes it;
* ``media/<path>`` — the tenant's media files, read from the configured
  storage; the shared ``public/`` tree is excluded except the tenant logo.

Primary keys and the foreign keys pointing at them are renumbered above the
highest id retained in the source database (other tenants' rows) plus a safety
gap, inside a transaction that is rolled back, so the same rows can be
reloaded beside other tenants without colliding. The tenant column is kept
as-is: the loader replaces it with the target tenant id.
"""

import csv
import json
import os
import posixpath
import re
import shutil
import tarfile
import tempfile
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.core.exceptions import FieldDoesNotExist
from django.core.files.storage import default_storage
from django.core.management.base import CommandError
from django.db import connection, transaction

from .models import Tenant

# Tenant configuration, exports and billing are never part of a snapshot.
EXCLUDED_TABLES = {"tenants_tenantsettings", "tenants_tenantexport", "saas_tenantsubscription"}
FILE_FIELD_TYPES = ("FileField", "ImageField")
IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
# Headroom above retained ids for rows inserted concurrently on the target.
ID_GAP = 1_000_000
PG_INT4_MAX = 2_147_483_647
INT_MAX_BY_TYPE = {"smallint": 32_767, "integer": PG_INT4_MAX, "bigint": 9_223_372_036_854_775_807}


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
    with transaction.atomic():
      with connection.cursor() as cursor:
        cursor.execute("SET LOCAL session_replication_role = replica")
        self._shift_ids(cursor, tables)
        self._restore_emails(cursor)
        for name, meta in tables.items():
          where, params = meta["filter"]
          path = data_dir / f"{name}.csv"
          sql = f'COPY (SELECT * FROM "{name}" WHERE {where}) TO STDOUT WITH (FORMAT csv, HEADER true)'  # nosec B608
          # Django's CursorWrapper.copy() does not forward params; use the driver cursor.
          with cursor.cursor.copy(sql, params) as copy, open(path, "wb") as handle:
            for chunk in copy:
              handle.write(chunk)
          counts[name] = self._count_csv(path)
        # Do not leak replica mode if the caller runs inside a wider transaction (tests).
        cursor.execute("SET LOCAL session_replication_role = origin")
        transaction.set_rollback(True)
    return counts

  def _restore_emails(self, cursor) -> None:
    """Strip importer collision suffixes so snapshots keep the original addresses."""
    pk = self.tenant.pk
    cursor.execute(
      'UPDATE "members_member" SET "email" = regexp_replace("email", %s, %s, \'i\') '  # nosec B608
      'WHERE tenant_id = %s AND "email" ~* %s',
      [r"([+](tenant|demo)[0-9]+)+@", "@", pk, r"[+](tenant|demo)[0-9]+@"],
    )

  def _shifted_columns(self, tables: dict[str, dict]) -> tuple[dict[str, set[str]], dict[tuple[str, str], str]]:
    fks = self._foreign_keys()
    linked = {name for name, meta in tables.items() if meta["kind"] in ("tenant", "parent")}
    columns: dict[str, set[str]] = {name: set() for name in tables}
    for name, meta in tables.items():
      if meta.get("pk"):
        columns[name].add(meta["pk"])
    targets: dict[tuple[str, str], str] = {}
    for table, table_fks in fks.items():
      if table not in tables:
        continue
      for src_col, dst_table, _ in table_fks:
        if dst_table in linked:
          columns[table].add(src_col)
          targets[(table, src_col)] = dst_table
    return columns, targets

  def _build_id_maps(
    self, cursor, tables: dict[str, dict], columns: dict[str, set[str]], pk_targets: dict[str, str]
  ) -> dict[str, str]:
    """Create temp tables mapping each exported row's old PK to its dense new PK."""
    maps: dict[str, str] = {}
    pending = set(columns)
    while pending:
      ready = sorted(name for name in pending if pk_targets.get(name) not in pending)
      if not ready:
        raise CommandError("Cyclic primary-key foreign keys between snapshot tables")
      for name in ready:
        meta = tables[name]
        pk, (where, params) = meta["pk"], meta["filter"]
        map_name = f"id_map_{len(maps)}"
        if target := pk_targets.get(name):
          sql = (
            f'CREATE TEMP TABLE "{map_name}" AS '  # nosec B608
            f'SELECT c."{pk}" AS old_pk, m.new_pk AS new_pk '
            f'FROM "{name}" c JOIN "{maps[target]}" m ON m.old_pk = c."{pk}" WHERE {where}'
          )
          cursor.execute(sql, params)
        else:
          cursor.execute(f'SELECT COALESCE(MAX("{pk}"), 0) FROM "{name}" WHERE NOT ({where})', params)  # nosec B608
          base = cursor.fetchone()[0] + ID_GAP
          sql = (
            f'CREATE TEMP TABLE "{map_name}" AS '  # nosec B608
            f'SELECT "{pk}" AS old_pk, %s + row_number() OVER (ORDER BY "{pk}") AS new_pk '
            f'FROM "{name}" WHERE {where}'
          )
          cursor.execute(sql, [base, *params])
        maps[name] = map_name
        pending.remove(name)
    return maps

  def _pk_targets(self, tables: dict[str, dict], columns: dict[str, set[str]]) -> dict[str, str]:
    targets: dict[str, str] = {}
    for name in columns:
      pk = tables[name].get("pk")
      for src_col, dst_table, _ in self._foreign_keys().get(name, []):
        if src_col == pk and dst_table in columns and dst_table != name:
          targets[name] = dst_table
    return targets

  def _validate_columns(self, tables: dict[str, dict], columns: dict[str, set[str]]) -> None:
    for name in columns:
      pk = tables[name].get("pk")
      if not pk:
        raise CommandError(f"Cannot scope exported rows of {name}: no primary key")
      if not IDENT_RE.match(name) or not IDENT_RE.match(pk):
        raise CommandError(f"Unexpected identifier: {name}.{pk}")
      for column in columns[name]:
        if not IDENT_RE.match(column):
          raise CommandError(f"Unexpected identifier: {name}.{column}")

  def _shift_ids(self, cursor, tables: dict[str, dict]) -> None:
    """Renumber exported rows above the highest retained id, remapping their FKs."""
    columns, targets = self._shifted_columns(tables)
    self._validate_columns(tables, columns)
    maps = self._build_id_maps(cursor, tables, columns, self._pk_targets(tables, columns))
    self._check_new_ids(cursor, tables, maps)
    for name in sorted(columns):
      pk, map_name = tables[name]["pk"], maps[name]
      # Update FKs before the PK, which locates the exported rows.
      for column in sorted(columns[name] - {pk}):
        cursor.execute(
          f'UPDATE "{name}" t SET "{column}" = m.new_pk '  # nosec B608
          f'FROM "{map_name}" mt, "{maps[targets[(name, column)]]}" m '
          f'WHERE t."{pk}" = mt.old_pk AND t."{column}" = m.old_pk'
        )
      cursor.execute(
        f'UPDATE "{name}" t SET "{pk}" = mt.new_pk FROM "{map_name}" mt WHERE t."{pk}" = mt.old_pk'  # nosec B608
      )
    for map_name in maps.values():
      cursor.execute(f'DROP TABLE "{map_name}"')

  def _check_new_ids(self, cursor, tables: dict[str, dict], maps: dict[str, str]) -> None:
    cursor.execute(
      "SELECT table_name, column_name, data_type FROM information_schema.columns "
      "WHERE table_schema = 'public' AND data_type IN ('smallint', 'integer', 'bigint')"
    )
    int_max = {(table, column): INT_MAX_BY_TYPE[data_type] for table, column, data_type in cursor.fetchall()}
    for name, map_name in maps.items():
      limit = int_max.get((name, tables[name]["pk"]))
      if limit is None:
        continue
      cursor.execute(f'SELECT MAX(new_pk) FROM "{map_name}"')  # nosec B608
      max_new = cursor.fetchone()[0]
      if max_new is not None and max_new > limit:
        raise CommandError(f"Cannot renumber {name}: new ids reach {max_new}, above {limit} for {tables[name]['pk']}")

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
