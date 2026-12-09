#!/usr/bin/env python3

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import string
import subprocess  # nosec B404
import stat
import sys
import tempfile
import time
from datetime import datetime, timezone
from urllib.request import Request, urlopen
from pathlib import Path


# ANSI colors
ON_RED = "\x1b[41m"
ON_GREEN = "\x1b[42m\x1b[1;37m"
ON_WHITE = "\x1b[47m\x1b[1;30m"
NC = "\x1b[0m"
ENV_PATH = Path(".env")  # set correctly with directory in functions

# Files shipped by a release and refreshed by 'upgrade'. .env is never touched.
DEPLOYMENT_FILES = (
  "docker-compose.yml",
  "env.example",
  "config/nginx/nginx.conf",
  "config/nginx/nginx.d/errors/413.html",
)
SCRIPT_FILE = "scripts/manage_cousins_matter.py"
MANAGED_FILES = (*DEPLOYMENT_FILES, SCRIPT_FILE)

# Checksums of the files install/upgrade left in place: the only way to tell a
# user edit from a pristine file.
MANIFEST_NAME = ".cousins-matter-manifest.json"

VERBOSE = True


########################
#  UTILITIES
########################
def verbose(*msg: str, **kwargs) -> None:
  """Will print the given message if verbose is enabled"""
  if VERBOSE:
    print(" ".join(hide_if_secret(m) for m in msg), flush=True, **kwargs)


def set_verbose(v: bool) -> None:
  """Will set the verbose flag"""
  global VERBOSE
  VERBOSE = v


def warning(*msg: str) -> None:
  """Will print the given message in RED to stderr but won't exist"""
  print(f"{ON_RED}{' '.join(hide_if_secret(m) for m in msg)}{NC}", file=sys.stderr)


def error(code: int, *msg: str) -> None:
  """Will print the given message to stderr and exit with the given code"""
  warning(*msg)
  sys.exit(code)


def framed(msg: str) -> str:
  """Will return the given message framed with '#'"""
  lines = msg.splitlines()
  max_len = max(len(line) for line in lines) + 4  # add 4 for padding (2 spaces + 2#)
  for i, line in enumerate(lines):
    lines[i] = f"# {line}" + " " * (max_len - len(line) - 3) + "#"
  return "\n".join(["#" * max_len] + lines + ["#" * max_len])


def get_regex(key: str) -> re.Pattern[str]:
  """Will return a regex pattern to match the given key in a .env file"""
  r = r"=('[^']+'|\"[^\"]+\"|[^\s]*)[\s]*(#.*)?$"
  return re.compile(f"^{key}{r}$", flags=re.MULTILINE)


def generate_key(allowed_chars: str, length: int = 64) -> str:
  """Will generate a random key of the given length using the allowed characters"""
  return "".join(secrets.choice(allowed_chars) for _ in range(length))


def strip_quotes(s: str) -> str:
  """Will strip quotes from the given string if it is enclosed in quotes"""
  if len(s) >= 2 and ((s[0] == s[-1]) and s[0] in ("'", '"')):
    return s[1:-1]
  return s


SECRET_MARK_PATTERN = re.compile(r"##!(.*?)!##", re.S)


def mark_as_secret(string: str) -> str:
  return f"##!{string}!##"


def hide_if_secret(string: str) -> str:
  return SECRET_MARK_PATTERN.sub("[***]", string)


def clean_secret_mark(string: str) -> str:
  return SECRET_MARK_PATTERN.sub(lambda m: m.group(1), string)


def run(
  cmd: list[str],
  check=True,
  capture_output=False,
  text=True,
  quiet=False,
  cwd: str | None = None,
  stdin=None,
  stdout=None,
):
  """Will run the given shell command and return the result"""
  verbose("$", " ".join(cmd))
  return subprocess.run(  # nosec B603
    [clean_secret_mark(c) for c in cmd],
    check=check,
    capture_output=capture_output,
    text=text,
    cwd=cwd,
    stdin=stdin,
    stdout=stdout,
  )


def require_docker():
  """Will check if docker is installed and raise an error if not"""
  try:
    subprocess.run(["docker", "--version"], check=True, capture_output=True, text=True)  # nosec B603, B607
  except Exception:
    error(1, "docker is not installed, please install it and restart the command")


def read_env() -> str | None:
  """Will return the content of the .env file"""
  try:
    return ENV_PATH.read_text(encoding="utf-8")
  except FileNotFoundError:
    error(1, f"{ENV_PATH} file not found")
    return None
  except Exception as ex:
    error(1, f"Failed to read {ENV_PATH}: {ex}")
    return None


def write_env(content: str) -> None:
  """Will write the given content to the .env file"""
  try:
    ENV_PATH.write_text(content, encoding="utf-8")
  except Exception as ex:
    error(1, f"Failed to write {ENV_PATH}: {ex}")


ENV_LINE_PATTERN = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*('[^']*'|\"[^\"]*\"|[^\s#]*)\s*(?:#.*)?$")


def load_env_file() -> None:
  """Load .env into the environment, keeping variables already set."""
  try:
    content = ENV_PATH.read_text(encoding="utf-8")
  except FileNotFoundError:
    return
  for line in content.splitlines():
    match = ENV_LINE_PATTERN.match(line)
    if match:
      os.environ.setdefault(match.group(1), strip_quotes(match.group(2)))


def docker_logs(container: str) -> str:
  """Will return the logs of the given container"""
  try:
    res = subprocess.run(["docker", "logs", container], check=False, capture_output=True, text=True)  # nosec B603, B607
    return res.stdout + (res.stderr or "")
  except Exception as ex:
    return str(ex)


def github_token() -> str | None:
  """Token used for the GitHub API and raw content (required for private repos).

  Reads GITHUB_TOKEN first, then GH_TOKEN (the name used by the gh CLI).
  """
  for var in ("GITHUB_TOKEN", "GH_TOKEN"):
    if token := os.environ.get(var):
      return token
  return None


def github_auth_hint() -> str:
  """Hint shown when a GitHub request fails and no token was provided."""
  return "" if github_token() else " (private repository? set GITHUB_TOKEN)"


def github_request(url: str) -> Request:
  """Request to GitHub API/raw with the token, if any."""
  headers = {"User-Agent": "manage-cousins-matter"}
  if token := github_token():
    headers["Authorization"] = f"Bearer {token}"
  return Request(url, headers=headers)


def github_latest_release(repo: str) -> str:
  """Will return the latest release tag of the given repo from GitHub API"""
  url = f"https://api.github.com/repos/{repo}/releases/latest"
  with urlopen(github_request(url)) as resp:  # nosec
    data = json.load(resp)
  tag = data.get("tag_name")
  if not tag:
    raise RuntimeError("Could not determine latest release tag from GitHub API")
  return tag


def get_github_base_url(repo: str, branch: str | None, release: str | None) -> str:
  """Will return the base URL for the given branch or release if branch is None.
  Default release is latest if branch is None"""
  if branch and not release:
    return f"https://raw.githubusercontent.com/{repo}/refs/heads/{branch}"
  else:
    release = release or "latest"
    if release == "latest":
      try:
        release = github_latest_release(repo)
      except Exception as ex:
        error(1, f"Failed to obtain latest release from GitHub: {ex}{github_auth_hint()}")
    return f"https://raw.githubusercontent.com/{repo}/refs/tags/{release}"


def download_github_file(file: str, dest: Path, base_url: str):
  """Will download file from GitHub and save it in the given destination
  Args:
      file: relative path of the file to download
      dest: destination path
      base_url: base URL to download from
  """
  url = f"{base_url}/{file}"
  verbose(f"Downloading {file} from {url}")
  try:
    dest.parent.mkdir(parents=True, exist_ok=True)
    # download url to dest file
    with urlopen(github_request(url)) as resp, open(dest, "wb") as f:  # nosec
      shutil.copyfileobj(resp, f)
  except Exception as ex:
    error(1, f"Downloading {file} failed: {ex}{github_auth_hint()}")


def local_checkout_file(rel_path: str, branch: str | None) -> Path | None:
  """Local copy of a file when the script runs inside a checkout of ``branch``.

  The install test on the private fork targets a branch that raw.githubusercontent.com
  cannot serve unauthenticated (404). When the script runs from a checkout of that
  very branch (the CI case), its files are exactly the tested content.
  """
  if not branch:
    return None
  root = Path(__file__).resolve().parents[1]
  try:
    current = run(
      ["git", "-C", str(root), "rev-parse", "--abbrev-ref", "HEAD"],
      check=True,
      capture_output=True,
      quiet=True,
    ).stdout.strip()
  except Exception:
    return None
  if current != branch:
    return None
  candidate = root / rel_path
  return candidate if candidate.is_file() else None


def download_V2_needed_files(
  directory: Path,
  repo: str,
  branch: str | None,
  release: str | None,
  local_files: bool = False,
):
  root = Path(__file__).resolve().parents[1]
  if local_files:
    # CI runs from a checkout of the tested ref: use its files instead of
    # downloading (the tested repo may be private, which raw GitHub cannot
    # serve unauthenticated) and test the code actually being built.
    for rel in DEPLOYMENT_FILES:
      dest = directory / rel
      source = root / rel
      if not source.is_file():
        error(1, f"Local file {rel} not found in the checkout {root}")
      verbose(f"Using local {rel} from {source}")
      dest.parent.mkdir(parents=True, exist_ok=True)
      shutil.copy(source, dest)
  else:
    base_url = get_github_base_url(repo, branch, release)
    for rel in DEPLOYMENT_FILES:
      dest = directory / rel
      if local := local_checkout_file(rel, branch):
        verbose(f"Using local {rel} from {local}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(local, dest)
      else:
        download_github_file(rel, dest, base_url)
  # copy myself to scripts/ (already downloaded)
  script_dir = directory / "scripts"
  script_dir.mkdir(parents=True, exist_ok=True)
  try:
    shutil.copy(__file__, script_dir)
  except shutil.SameFileError:
    pass


def file_hash(path: Path) -> str | None:
  """sha256 of the file, None when it does not exist"""
  return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def read_manifest(directory: Path) -> dict:
  """Deployment manifest written by install/upgrade; empty when absent or unreadable"""
  try:
    return json.loads((directory / MANIFEST_NAME).read_text(encoding="utf-8"))
  except FileNotFoundError:
    return {}
  except Exception as ex:
    warning(f"Ignoring unreadable {MANIFEST_NAME}: {ex}")
    return {}


def write_manifest(directory: Path, manifest: dict) -> None:
  try:
    (directory / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
  except Exception as ex:
    error(1, f"Failed to write {directory / MANIFEST_NAME}: {ex}")


def new_manifest(directory: Path) -> dict:
  """Manifest for the files currently in place: all pristine as installed"""
  files = {}
  for rel in MANAGED_FILES:
    if h := file_hash(directory / rel):
      files[rel] = {"applied": h, "upstream": h}
  return {"version": 1, "files": files}


def file_action(local_hash: str | None, upstream_hash: str, entry: dict) -> str:
  """How to treat one managed file: up-to-date, updated, kept, conflict or missing.

  A file is safe to overwrite only when it is still the version we installed
  (entry['applied']): any local edit wins over the release version.
  """
  if local_hash is not None and local_hash == upstream_hash:
    return "up-to-date"
  if local_hash is None:
    return "missing"
  if local_hash == entry.get("applied"):
    return "updated"
  if upstream_hash == entry.get("upstream"):
    return "kept"
  return "conflict"


def merge_managed_files(
  directory: Path, staged: Path, manifest: dict, force: bool = False, apply: bool = True
) -> dict[str, str]:
  """Apply the staged release files to the deployment; returns {relative path: status}"""
  files = manifest.setdefault("files", {})
  statuses = {}
  for rel in MANAGED_FILES:
    source = staged / rel
    target = directory / rel
    upstream_hash = file_hash(source)
    if upstream_hash is None:
      error(1, f"{rel} was not downloaded")
    local_hash = file_hash(target)
    entry = files.get(rel) or {}
    if rel == "env.example" and local_hash is None:
      # install consumes the template (it becomes .env): restore it so the
      # operator can compare and so missing_env_keys() has a reference
      status = "updated"
    else:
      status = file_action(local_hash, upstream_hash, entry)
    if force and status in ("updated", "kept", "conflict", "missing"):
      status = "updated"
    statuses[rel] = status
    if not apply:
      continue
    if status == "updated":
      target.parent.mkdir(parents=True, exist_ok=True)
      shutil.copy(source, target)
      files[rel] = {"applied": upstream_hash, "upstream": upstream_hash}
    elif status == "up-to-date":
      files[rel] = {"applied": upstream_hash, "upstream": upstream_hash}
    else:  # kept, conflict or missing
      if status != "kept":
        # local edit (or removal) wins: leave the release version next to it
        new_file = target.with_name(target.name + ".new")
        new_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(source, new_file)
      # keep the hash of the last version we wrote so the local edit keeps
      # winning when a later release changes the same file
      files[rel] = {**entry, "upstream": upstream_hash}
  return statuses


def check_cousins_matter_is_down(container_name: str):
  """Check if Cousins Matter is down
  will check containers and networks with name starting with cousins-matter
  """
  try:
    result = run(
      [
        "docker",
        "ps",
        "-a",
        "--filter",
        f"name={container_name}",
        "--format",
        "json",
      ],
      check=True,
      capture_output=True,
      text=True,
    )
    if result.returncode != 0:
      error(1, f"Unable to check if {container_name} is down")
    containers = json.loads(f"[{','.join(result.stdout.splitlines())}]")
    errors = []
    for container in containers:
      name = container.get("Names", "")
      state = container.get("State", "")
      status = container.get("Status", "")
      match state:
        case "running":
          errors.append(f"""{name} is already running ({status}),
please stop it and remove the container before running this script""")
        case "exited":
          errors.append(f"""{name} is already stopped ({status})
but the container is still there, please remove it before running this script""")
        case _:
          errors.append(f"""{name} is in an unknown state ({state}),
please remove the container before running this script""")
  except subprocess.CalledProcessError as e:
    error(1, f"Unable to check if {container_name} containers are down: {e}")

  result = run(
    ["docker", "network", "ls", "--filter", f"name={container_name}", "-q"],
    check=True,
    capture_output=True,
    text=True,
  )

  if result.returncode != 0:
    error(1, f"Unable to check if {container_name} networks are down")
  if result.stdout != "":
    errors.append(f"""This {container_name} network is still up: {result.stdout},
please remove it before running this script""")
  if errors:
    error(1, "\n".join(errors))


def create_password(key: str, allowed_chars: str, label: str) -> str:
  """Ensure KEY exists in env file; otherwise create it"""
  key_regex = get_regex(key)
  env = read_env() or ""
  match = key_regex.search(env)
  if not match or strip_quotes(match.group(1)) == "":
    verbose(f"Generating {label} password...")
    new_pass = generate_key(allowed_chars, 16)
    if not match:
      env += f"\n{key}='{new_pass}'\n"
    else:
      env = env.replace(match.group(0), f"{key}='{new_pass}'")
    write_env(env)
    return new_pass
  else:
    verbose(f"{label.capitalize()} password already exists, skipping...")
    return strip_quotes(match.group(1))


def create_pg_password():
  """Ensure POSTGRES_PASSWORD exists in env file; otherwise create"""
  return create_password("POSTGRES_PASSWORD", string.ascii_letters + string.digits + "./_*", "postgres")


def create_redis_password():
  """Ensure REDIS_PASSWORD exists in env file; otherwise create"""
  return create_password("REDIS_PASSWORD", string.ascii_letters + string.digits, "redis")


def ensure_boto3() -> None:
  """Install boto3 for this interpreter so the backup command can upload to S3.

  boto3 is only imported by the backup command; it is installed here so that
  the script does not depend on the host having it beforehand.
  """
  import importlib.util

  if importlib.util.find_spec("boto3"):
    return

  verbose("Installing boto3 (required by the backup command)...")
  pip = [sys.executable, "-m", "pip", "install"]
  if sys.prefix == sys.base_prefix:  # not a virtualenv
    pip.append("--user")
  result = run([*pip, "boto3"], check=False)
  if result.returncode != 0:
    # Debian/Ubuntu system Pythons also refuse --user (PEP 668).
    result = run([*pip, "--break-system-packages", "boto3"], check=False)
  if result.returncode != 0:
    warning("boto3 could not be installed; the backup command will not be able to upload to S3 until it is.")


#######################################
#  ROTATE SECRETS
#######################################


def rotate_secrets(args: argparse.Namespace | None = None) -> int:
  "Rotate SECRET_KEY in .env and maintain PREVIOUS_SECRET_KEYS"
  # regex and allowed chars
  SEC_REGEX = get_regex("SECRET_KEY")
  PREV_REGEX = get_regex("PREVIOUS_SECRET_KEYS")
  # Allowed characters for SECRET_KEY
  SECRET_KEY_ALLOWED_CHARS = string.ascii_letters + string.digits + "!@#^*()_-+{}[]:?."

  # Load .env
  env = read_env()
  assert env is not None  # nosec B101
  # If SECRET_KEY missing: create and append comment + keys, then exit 1
  secret_match = SEC_REGEX.search(env)
  if secret_match is None:
    verbose("no SECRET_KEY variable found in .env, generating one")
    new_key = generate_key(SECRET_KEY_ALLOWED_CHARS)
    env += f"""
# Don't change these 2 lines, they are automatically generated by rotate-secrets.sh
SECRET_KEY='{new_key}'
PREVIOUS_SECRET_KEYS=''
"""
    write_env(env)
    return 1

  old_secret = strip_quotes(secret_match.group(1))
  # Rotate SECRET_KEY
  new_key = generate_key(SECRET_KEY_ALLOWED_CHARS)
  env = env.replace(secret_match.group(0), f"SECRET_KEY='{new_key}'")

  # Update PREVIOUS_SECRET_KEYS
  prev_secret_match = PREV_REGEX.search(env)
  if prev_secret_match is None:  # no prev secrets, generate one
    env += f"\nPREVIOUS_SECRET_KEYS='{old_secret}'\n"
  else:
    prev_val = strip_quotes(prev_secret_match.group(1))
    combined = f"{prev_val},{old_secret}" if old_secret else prev_val
    env = env.replace(prev_secret_match.group(0), f"PREVIOUS_SECRET_KEYS='{combined}'\n")

  write_env(env)

  verbose("""Old SECRET_KEY added to PREVIOUS_SECRET_KEYS in .env
SECRET_KEY rotated successfully""")
  return 0


#######################################
#  DATABASE BACKUP
#######################################


def backup(args: argparse.Namespace) -> int:
  """Dump, verify and prune the database, then upload it when configured.

  pg_dump/pg_restore run inside the postgres container: the client always
  matches the server major version and the application image needs no
  PostgreSQL client. Dumps land in ./backup, mounted at /backup in postgres,
  so the restore drill sees the same files.
  """
  # Run from the compose project root whatever the caller's directory.
  os.chdir(Path(__file__).resolve().parents[1])
  # Options may also live in .env; the process environment still wins.
  load_env_file()
  keep_days = args.keep_days if args.keep_days is not None else int(os.getenv("BACKUP_KEEP_DAYS", "14"))
  s3_bucket = args.s3_bucket if args.s3_bucket is not None else os.getenv("BACKUP_S3_BUCKET", "")
  s3_endpoint_url = args.s3_endpoint_url if args.s3_endpoint_url is not None else os.getenv("BACKUP_S3_ENDPOINT_URL", "")
  s3_prefix = args.s3_prefix if args.s3_prefix is not None else os.getenv("BACKUP_S3_PREFIX", "db-backups")
  os.umask(0o022)  # dumps must stay readable by the container's postgres user
  backup_dir = Path("backup")
  backup_dir.mkdir(exist_ok=True)
  name = f"cmm-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.dump"
  out = backup_dir / name

  # POSTGRES_USER/POSTGRES_DB come from the container's own environment; the
  # official image trusts local socket connections, so no password is needed.
  dump_cmd = [
    "docker",
    "compose",
    "exec",
    "-T",
    "postgres",
    "sh",
    "-c",
    'pg_dump --format=custom --compress=9 --no-owner --no-privileges -U "$POSTGRES_USER" -d "$POSTGRES_DB"',
  ]
  with open(out, "wb") as f:
    if run(dump_cmd, check=False, stdout=f).returncode != 0:
      out.unlink(missing_ok=True)
      error(1, "pg_dump FAILED, no dump written")

  # A dump that does not list is not restorable. Pipe it in so the container
  # never needs read access to the host file.
  with open(out, "rb") as f:
    verify_cmd = ["docker", "compose", "exec", "-T", "postgres", "pg_restore", "--list"]
    if run(verify_cmd, check=False, stdin=f).returncode != 0:
      out.unlink(missing_ok=True)
      error(1, f"dump verification FAILED, removed {out}")

  cutoff = time.time() - keep_days * 86400
  for old in backup_dir.glob("cmm-*.dump"):
    if old.stat().st_mtime < cutoff:
      old.unlink()
  verbose(f"Backup written: {out} ({out.stat().st_size // 1024} KiB), keeping {keep_days} days")

  if not s3_bucket:
    return 0
  try:
    import boto3  # lazy: only the S3 upload needs it
  except ImportError:
    error(1, "BACKUP_S3_BUCKET is set but boto3 is missing; dump stays local")

  # Same library as the application's media storage (django-storages[s3]).
  # Explicit BACKUP_S3_* credentials keep this provider-neutral; when they are
  # unset, boto3 falls back to its own credential chain (AWS_* env, ~/.aws).
  key = f"{s3_prefix}/{name}".lstrip("/")
  client = boto3.client(
    "s3",
    endpoint_url=s3_endpoint_url or None,
    aws_access_key_id=os.getenv("BACKUP_S3_ACCESS_KEY_ID") or None,
    aws_secret_access_key=os.getenv("BACKUP_S3_SECRET_ACCESS_KEY") or None,
  )
  client.upload_file(str(out), s3_bucket, key)
  verbose(f"Uploaded to s3://{s3_bucket}/{key}")
  return 0


#######################################
#  UPGRADE
#######################################

STATUS_LABELS = {
  "up-to-date": "already up to date",
  "updated": "updated",
  "kept": "kept (modified locally, unchanged in the release)",
  "conflict": "kept (modified locally, changed by the release)",
  "missing": "missing locally",
}


def missing_env_keys(directory: Path, example: Path) -> list[str]:
  """Keys declared in env.example but absent from .env, to suggest after an upgrade"""
  env = directory / ".env"
  if not example.is_file() or not env.is_file():
    return []

  def keys(path: Path) -> set[str]:
    return {m.group(1) for line in path.read_text(encoding="utf-8").splitlines() if (m := ENV_LINE_PATTERN.match(line))}

  return sorted(keys(example) - keys(env))


def report_upgrade(directory: Path, example: Path, statuses: dict[str, str], dry_run: bool) -> None:
  lines = ["Deployment files" + (" (dry run, nothing written):" if dry_run else ":")]
  lines += [f"  {rel}: {STATUS_LABELS[status]}" for rel, status in statuses.items()]
  print(framed("\n".join(lines)))
  if missing := missing_env_keys(directory, example):
    print(framed("env.example declares variables missing from .env:\n" + "\n".join(f"  {key}" for key in missing)))
  if any(status in ("conflict", "missing") for status in statuses.values()):
    if dry_run:
      print(framed("Run again without --dry-run to write the release version of these files next to them as .new."))
    else:
      print(
        framed("""The release version of these files was written next to them as .new. Compare it with
the original (e.g. 'diff -u docker-compose.yml docker-compose.yml.new'), merge what you need, then delete the .new file.""")
      )


def stage_release_files(staged: Path, repo: str, branch: str | None, release: str | None) -> None:
  """Download the managed files of a release into staged/, from the checkout when possible"""
  base_url = get_github_base_url(repo, branch, release)
  for rel in MANAGED_FILES:
    dest = staged / rel
    if local := local_checkout_file(rel, branch):
      verbose(f"Using local {rel} from {local}")
      dest.parent.mkdir(parents=True, exist_ok=True)
      shutil.copy(local, dest)
    else:
      download_github_file(rel, dest, base_url)


def upgrade(args):
  """Refresh the deployment files from a release without clobbering local edits"""
  require_docker()
  directory = Path(args.directory or os.getcwd()).resolve()
  global ENV_PATH
  ENV_PATH = directory / ".env"
  if not (directory / "docker-compose.yml").is_file():
    error(1, f"{directory} does not look like a Cousins Matter deployment (no docker-compose.yml)")
  if not ENV_PATH.is_file():
    error(1, f"{ENV_PATH} not found, run this command from the deployment directory")
  os.chdir(directory)

  manifest = read_manifest(directory)
  with tempfile.TemporaryDirectory(prefix="cmm-upgrade-") as tmp:
    staged = Path(tmp)
    stage_release_files(staged, args.github_repo, args.branch, args.release)
    statuses = merge_managed_files(directory, staged, manifest, force=args.force, apply=not args.dry_run)
    if not args.dry_run:
      write_manifest(directory, manifest)
    report_upgrade(directory, staged / "env.example", statuses, dry_run=args.dry_run)
  if args.dry_run:
    return

  verbose("Pulling images...")
  if run(["docker", "compose", "pull"], check=False).returncode != 0:
    error(
      1, "docker compose pull failed; files were updated, fix the error then run 'docker compose pull && docker compose up -d'"
    )
  verbose("Starting containers...")
  if run(["docker", "compose", "up", "-d"], check=False).returncode != 0:
    error(1, "docker compose up -d failed; files were updated, fix the error then run 'docker compose up -d'")
  # the nginx config is bind-mounted: up -d does not reload it
  if any(status == "updated" for rel, status in statuses.items() if rel.startswith("config/nginx/")):
    verbose("Restarting nginx...")
    if run(["docker", "compose", "restart", "nginx"], check=False).returncode != 0:
      warning("nginx could not be restarted; run 'docker compose restart nginx' to apply the new configuration")
  print(framed("Cousins Matter upgraded. Check the logs with 'docker compose logs -f'"))


#######################################
#  V1.X TO V2 MIGRATION FUNCTIONS
#######################################


def check_if_cousins_matter_V1_directory(directory: Path):
  """Will check if the given directory is a Cousins Matter V1.x project directory"""
  make_sure = f"{ON_RED}Please make sure first you are in a cousins-matter V1.x directory before running this script{NC}"
  global ENV_PATH
  ENV_PATH = directory / ".env"
  if not ENV_PATH.is_file():
    error(10, "No .env file found in the directory.", make_sure)
  if not (directory / "docker-compose.yml").is_file():
    error(11, "No docker-compose.yml file found in the directory.", make_sure)
  data_dir = directory / "data"
  if not data_dir.is_dir():
    error(12, "No data directory found in the directory.", make_sure)
  if not (data_dir / "db.sqlite3").is_file():
    error(13, "No db.sqlite3 file found in the data directory.", make_sure)
  media_dir = directory / "media"
  if not media_dir.is_dir():
    error(14, "No media directory found in the directory.", make_sure)


def check_permissions(directory: Path):
  media_dir = directory / "media"
  all_dirs = [media_dir] + [d for d in media_dir.rglob("*/")]
  cur_uid = os.getuid()
  warn = False
  try:
    for dir in all_dirs:
      st = dir.stat()
      if st.st_uid == 1000:
        if (st.st_mode & stat.S_IWUSR) != stat.S_IWUSR:  # dir is not writable by user 1000
          if cur_uid == st.st_uid or cur_uid == 0:  # current user is also 1000 or root, let's chmod
            dir.chmod(st.st_mode | stat.S_IWUSR)
          else:
            warn = True
            break
      else:
        warn = True
        break
  except Exception as ex:
    error(14, f"Error while checking permissions: {ex}")
  finally:
    if warn:
      warning(f"media directory {media_dir} and ALL its subdirectories must be owned and writable by user 1000")
      warning("Please, run the 2 following commands before tryning to start Cousins Matter:")
      print(f"{ON_WHITE}sudo chown -R 1000:1000 {media_dir}{NC}")
      print(f"{ON_WHITE}sudo chmod -R u+w {media_dir}{NC}")


def migrate_sqlite3_to_postgres(pg_pwd: str):
  """Will run the database migration from sqlite3 to postgres"""
  # Start postgres and wait for readiness
  verbose("Starting postgres server...")
  r = run(
    ["docker", "compose", "up", "-d", "--wait", "--wait-timeout", "30", "postgres"],
    check=False,
  )
  if r.returncode != 0:
    run(["docker", "compose", "logs", "postgres"], check=False)
    run(["docker", "compose", "down", "-v", "postgres"], check=False)
    error(
      17,
      """Postgres failed to start, see error message above, try to fix it, then rerun this script""",
    )
  verbose("Postgres is ready, starting migration...")

  # Run pgloader
  arch = os.uname().machine
  match arch:
    case "aarch64":
      pgloader_image = "ghcr.io/notagshen/pgloader-arm64:latest"
    case "x86_64":
      pgloader_image = "dimitri/pgloader:latest"
    case _:
      raise RuntimeError(f"Unsupported OS architecture: {arch}")

  postgres_user = os.getenv("POSTGRES_USER") or "cousinsmatter"
  postgres_db = os.getenv("POSTGRES_DB") or "cousinsmatter"
  postgres_port = os.getenv("POSTGRES_PORT") or "5432"
  r = run(
    [
      "docker",
      "run",
      "--entrypoint",
      "pgloader",
      "-v",
      "./data:/data",
      "--network",
      "cousins_matter_network",
      "--name",
      "cousins-matter-pgloader",
      pgloader_image,
      "sqlite:///data/db.sqlite3",
      f"postgresql://{postgres_user}:{mark_as_secret(pg_pwd)}@postgres:{postgres_port}/{postgres_db}",
    ],
    check=False,
  )
  if r.returncode != 0:
    run(["docker", "down", "-v", "postgres"], check=False)
    run(["docker", "rm", "-v", "cousins-matter-pgloader"], check=False)
    error(
      16,
      """Database migration failed, see error message, try to fix it, then rerun this script""",
    )

  verbose("Database migration done, removing pgloader container...")
  subprocess.run(["docker", "container", "rm", "cousins-matter-pgloader"], check=False)  # nosec B603, B607

  print(f"""
{ON_GREEN}Your database has now been migrated to postgres, you can start Cousins Matter with 'docker compose up -d'{NC}
{ON_RED}IMPORTANT:{NC}
{ON_WHITE}Don't remove the db.sqlite3 file until you have checked that the postgres database has been correctly
initialized.{NC}
Navigate in your site and check that all data is there.
{ON_RED}TIP:{NC} You can also have a look at the migration log in the table above and check that the number of migrated
rows is correct.
Look specifically at 'members_member' (the number of members), 'galleries_gallery' (the number of galleries),
'galleries_photo' (the number of photos), 'forum_post' (the number of forum posts), 'chat_chatroom' and 'chat_privatechatroom'
(the number of public and private chat rooms), 'polls_poll' (the number of polls), 'classified_ads_classifiedad' (the number
of classified ads), and 'troves_trove' (the number of \"treasures\") to make sure they are correct.
If everything is correct, you can remove the db.sqlite3 file.
As redis is now using a named volume, you can remove the redis data directory if you want to, and thus the whole data
directory which is not needed anymore.
""")


def migrate_v1_v2(args):
  """Migrates Cousins Matter from v1 to v2."""

  directory = Path(args.directory).resolve()

  # check docker is installed
  require_docker()

  verbose(f"{ON_WHITE}Migrating Cousins Matter from v1.x to v2...{NC}")
  verbose(f"Checking if directory {directory} looks like a cousins-matter project...")

  if not directory.exists() or not directory.is_dir():
    error(1, f"Error: directory {directory} does not exist")

  os.chdir(directory)

  check_if_cousins_matter_V1_directory(directory)

  check_cousins_matter_is_down(args.container_name)

  check_permissions(directory)

  # add the new needed postgres and redis passwords to .env
  pg_pwd = create_pg_password()
  create_redis_password()

  verbose("Creating config and static directories...")
  Path("config").mkdir(parents=True, exist_ok=True, mode=0o777)
  Path("static").mkdir(parents=True, exist_ok=True, mode=0o777)

  # verbose(f"Fixing permissions...")
  # fix_permissions()

  verbose("Downloading v2 scripts...")
  download_V2_needed_files(directory, repo=args.github_repo, branch=args.branch, release=args.release)
  write_manifest(directory, new_manifest(directory))

  verbose("Rotating secrets...")
  rotate_secrets()

  verbose("Migrating database...")
  migrate_sqlite3_to_postgres(pg_pwd)

  verbose("Pulling new docker images...")
  run(["docker", "compose", "pull"])


####################################
# INSTALLATION FUNCTIONS
####################################
def ensure_empty_directory(directory: Path):
  """Ensure the directory is empty, create it if it doesn't exist
  Check if it contains any entry which is not scripts, media or static directory
  """
  if not directory.exists():
    directory.mkdir(parents=True, exist_ok=True)
    return

  def is_nok_dir(x: Path) -> bool:
    return not x.is_dir() or x.name not in ["scripts", "media", "static"]

  if any(is_nok_dir(x) for x in directory.iterdir()):
    error(
      1,
      f"{directory} is not empty, cousins-matter must be installed in an empty directory.",
    )


def check_envfile(directory: Path, review_environment: bool):
  """Check for .env file existence
  If review_environment is True, ensure .env exists; if not, print warning
  Otherwise, ensure directory is empty and move .env to .env.old if it exists after printing warning
  """
  global ENV_PATH
  ENV_PATH = directory / ".env"
  if review_environment:
    if not ENV_PATH.exists():
      print(
        framed("""WARNING! '-e' param was provided and skipped dowloading env.example. However, .env
does not exist in this directory. Please check env.example, .env.old if it exists, and
create a .env file to make sure all required variables are present.""")
      )
  else:
    # Normal install: ensure directory is empty and move .env to .env.old if it exists
    ensure_empty_directory(directory)
    if ENV_PATH.exists():
      print(
        framed("""WARNING! .env already existed and as been moved to .env.old
WARNING! Recreating a new .env file from env.example
WARNING! Please check .env and copy the variables from .env.old to .env when it makes sense.""")
      )
      try:
        ENV_PATH.replace(ENV_PATH.with_name(".env.old"))
      except Exception as ex:
        error(
          1,
          f"Failed to move {ENV_PATH} to {ENV_PATH.with_name('.env.old')}: {ex}",
        )


def get_directory(review_environment: bool, directory_arg: str | None):
  """Resolve directory based on review_environment param. directory_arg param is optional and comes from argv.
  Creates media and config directories if they do not exist.
  """
  cwd = Path.cwd()
  if review_environment:  # review environment only
    target_dir = Path(directory_arg or cwd).resolve()
    # Ensure we're running from scripts dir
    script_dir_name = Path(__file__).resolve().parent.name
    if script_dir_name != "scripts":
      error(
        1,
        "this script should be run from the scripts directory if -e selected. Are you in a devt environment?",
      )
  else:
    target_dir = Path(directory_arg or (cwd / "cousins-matter")).resolve()

  try:
    target_dir.mkdir(parents=True, exist_ok=False)
    verbose(f"directory {target_dir} does not exist, creating it...")
  except FileExistsError:
    verbose(f"directory {target_dir} already exists.")

  check_envfile(target_dir, review_environment)

  os.chdir(target_dir)
  try:
    target_dir.chmod(0o777)
  except Exception as ex:
    error(1, f"Failed to set permissions for {target_dir}: {ex}")

  Path("media").mkdir(parents=True, exist_ok=True, mode=0o777)
  Path("config").mkdir(parents=True, exist_ok=True, mode=0o777)
  Path("static").mkdir(parents=True, exist_ok=True, mode=0o777)
  # mkdir() mode is umask-masked (0777 -> 0755): the container runs as uid 1000
  # (cm_user), which must be able to write media/ even when the installer runs
  # as another user (e.g. the GitHub runner, uid 1001).
  for d in ("media", "config", "static"):
    Path(d).chmod(0o777)

  return target_dir


def install_cousins_matter(args):
  """
  install files and directories for Cousins Matter.
  see --help for more details
  """

  require_docker()
  check_cousins_matter_is_down(args.container_name)  # just in case we have sevaral tests running at the same moment
  directory = get_directory(args.review_environment, args.directory)

  if not args.review_environment:
    # Normal install: download files
    download_V2_needed_files(directory, args.github_repo, args.branch, args.release, local_files=args.local_files)
    write_manifest(directory, new_manifest(directory))

    # Create .env from env.example if .env is missing
    verbose("Creating .env from env.example...")
    try:
      ENV_PATH.with_name("env.example").replace(ENV_PATH)
    except Exception as ex:
      error(1, f"Failed to create .env from env.example: {ex}")

  verbose("Generating secret key...")
  rotate_secrets()

  create_pg_password()
  create_redis_password()
  ensure_boto3()

  if args.review_environment:
    print(framed("Review of cousins-matter env done"))
  else:
    print(framed("         Installation of Cousins Matter done!         "))
    if not args.no_editor:
      print("""
An editor will open in a few seconds to udpate .env file. Please adapt it to your needs before starting the site.
TAKE INTO ACCOUNT THE POSSIBLE WARNINGS ON .env above
(don't change the SECRET_KEY, POSTGRES_PASSWORD and REDIS_PASSWORD, they were generated automatically).
You can hit Ctrl-C to skip the editor if you want to see more details about the warnings above and edit manually .env
""")
      for i in range(10, 0, -1):
        print(f"The editor will open in {i} seconds...\r", end="", flush=True)
        time.sleep(1)
      print()  # newline after countdown
      editor = os.environ.get("EDITOR", "editor")
      try:
        run([editor, str(ENV_PATH)], check=True)
      except Exception as e:
        print(
          f"{ON_RED}Couldn't start the editor automatically ({e}), please start it manually and edit the {ENV_PATH} file.{NC}"
        )

      print(
        framed(f"""
Once your environment variables are set properly in {str(ENV_PATH)}, you can cd to your directory
{directory} and start the container with 'docker compose up -d'
You can check the logs with 'docker compose logs -f'""")
      )
    else:
      print(
        framed(f"""
You can now edit .env to set your environment variables, then cd to your directory
{directory} and start the container with 'docker compose up -d'
You can check the logs with 'docker compose logs -f'""")
      )


######################
# MAIN
######################
def main(argv=None):
  if argv is None:
    argv = sys.argv[1:]

  # Main parser (global options)
  parser = argparse.ArgumentParser(
    prog="manage_cousins_matter",
    description="""
Manage Cousins Matter utilities. Provides several commands (see below). To get help on a specific command, use:
manage_cousins_matter <command> -h""",
  )
  # Global options (can be placed before the subcommand)
  parser.add_argument(
    "-q",
    "--quiet",
    action="store_true",
    dest="quiet",
    help="quiet mode (default mode is verbose)",
  )

  parser.add_argument(
    "-n",
    "--container_name",
    dest="container_name",
    default="cousins-matter",
    help="Container name (default is 'cousins-matter')",
  )

  parser.add_argument(
    "-R",
    "--github_repo",
    dest="github_repo",
    default="leolivier/cousins-matter",
    help="Github repository from where to download artifacts (default is 'leolivier/cousins-matter')",
  )

  # Subcommands
  subparsers = parser.add_subparsers(dest="command", required=True, help="command")

  # Migrate subcommand
  p_migrate = subparsers.add_parser(
    "migrate-v1-v2",
    help="""
Migrates Cousins Matter from v1.x to v2: after some checks, migrates the sqlite3 database to postgres, downloads v2 files
from GitHub, and rotates the secret key.
    """,
  )
  p_migrate.add_argument(
    "-d",
    "--directory",
    dest="directory",
    default=os.getcwd(),
    help="cousins-matter directory (default: current directory)",
  )
  p_migrate.add_argument(
    "-b",
    "--branch",
    dest="branch",
    default=None,
    help="""
branch to use (default: none, -r always takes precedence)""",
  )
  p_migrate.add_argument(
    "-r",
    "--release",
    dest="release",
    default=None,
    help="""
release to use (default: latest release, takes precedence over -b)""",
  )
  p_migrate.set_defaults(func=migrate_v1_v2)

  # Install subcommand
  p_install = subparsers.add_parser(
    "install",
    help="""
Install Cousins Matter local files and directories. After some checks, it will download a few files
from GitHub. Then, it will rotate/generate the secret key and the postgres and redis passwords if missing,
create needed directories with appropriate permissions, and finally open an editor on .env after a countdown.
    """,
  )
  p_install.add_argument(
    "-e",
    "--review-environment",
    action="store_true",
    dest="review_environment",
    help="""
review environment only. No download, assumes .env and the files needed to be downloaded are already there,
ie in a CI/CD workflow""",
  )
  p_install.add_argument(
    "-d",
    "--directory",
    dest="directory",
    default=None,
    help="""
the target directory where cousins-matter will be installed. Defaults is "." if -e is specified, otherwise
./cousins-matter. In this case, directory must either not exist or be empty.""",
  )
  p_install.add_argument(
    "-b",
    "--branch",
    dest="branch",
    default=None,
    help="""
branch to use for downloading files from GitHub (default: none, -r always takes precedence)""",
  )
  p_install.add_argument(
    "-r",
    "--release",
    dest="release",
    default=None,
    help="""
Release to use for downloading files from GitHub (default: latest release, always takes precedence over -b)""",
  )
  p_install.add_argument(
    "-n",
    "--no-editor",
    dest="no_editor",
    action="store_true",
    help="""
do not start an editor to edit .env at the end of the process""",
  )
  p_install.add_argument(
    "-l",
    "--local-files",
    dest="local_files",
    action="store_true",
    help="""
copy the deployment files from the current checkout instead of downloading them
from GitHub (used by CI, which tests the code being built)""",
  )
  p_install.set_defaults(func=install_cousins_matter)

  # Rotate secrets subcommand
  p_rotate_secrets = subparsers.add_parser(
    "rotate-secrets",
    help="""
Rotate SECRET_KEY and update PREVIOUS_SECRET_KEYS in .env""",
  )
  p_rotate_secrets.set_defaults(func=rotate_secrets)

  # Backup subcommand
  p_backup = subparsers.add_parser(
    "backup",
    help="""
Dump, verify and prune the database from the host, then upload it when an S3 bucket is configured""",
  )
  p_backup.add_argument(
    "-k",
    "--keep-days",
    dest="keep_days",
    type=int,
    default=None,
    help="local retention in days (default: BACKUP_KEEP_DAYS or 14)",
  )
  p_backup.add_argument(
    "--s3-bucket",
    dest="s3_bucket",
    default=None,
    help="upload to this bucket when set (default: BACKUP_S3_BUCKET)",
  )
  p_backup.add_argument(
    "--s3-endpoint-url",
    dest="s3_endpoint_url",
    default=None,
    help="endpoint for the S3 upload (default: BACKUP_S3_ENDPOINT_URL)",
  )
  p_backup.add_argument(
    "--s3-prefix",
    dest="s3_prefix",
    default=None,
    help="object prefix (default: BACKUP_S3_PREFIX or db-backups)",
  )
  p_backup.set_defaults(func=backup)

  # Upgrade subcommand
  p_upgrade = subparsers.add_parser(
    "upgrade",
    help="""
Refresh docker-compose.yml, env.example, the nginx config and this script from a release without
overwriting local edits, then pull the images and restart the containers. Files edited locally and
changed by the release are left in place and the release version is written next to them as .new""",
  )
  p_upgrade.add_argument(
    "-d",
    "--directory",
    dest="directory",
    default=os.getcwd(),
    help="Cousins Matter directory (default: current directory)",
  )
  p_upgrade.add_argument(
    "-b",
    "--branch",
    dest="branch",
    default=None,
    help="branch to use (default: none, -r always takes precedence)",
  )
  p_upgrade.add_argument(
    "-r",
    "--release",
    dest="release",
    default=None,
    help="release to use (default: latest release, takes precedence over -b)",
  )
  p_upgrade.add_argument(
    "--dry-run",
    dest="dry_run",
    action="store_true",
    help="download and report what would change, write nothing, do not pull or restart",
  )
  p_upgrade.add_argument(
    "--force",
    dest="force",
    action="store_true",
    help="overwrite locally modified files too (.env is never touched)",
  )
  p_upgrade.set_defaults(func=upgrade)

  # Parse and execution
  args = parser.parse_args(argv)
  set_verbose(not args.quiet)

  # Call the function linked to the subcommand
  args.func(args)


if __name__ == "__main__":
  main()
