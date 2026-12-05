#!/bin/sh

# Upgrades a v2 instance to v3 on the same PostgreSQL volume and checks the
# result. Expected to be run from the root of the dev environment project,
# after .env exists and has SECRET_KEY and POSTGRES_PASSWORD set (CI runs
# `manage_cousins_matter.py install -e -n -d "$GITHUB_WORKSPACE"` first).
#
# Pulls the published v2.6.1 image from GHCR; override it with V2_IMAGE.

# import utils functions and variables
# shellcheck source=SCRIPTDIR/test_utils.sh
. "$(cd "$(dirname "$0")" && pwd)"/test_utils.sh

get_args "Runs a V2 to V3 cousins matter upgrade test" "$@"
set_variables

script_dir=$(cd "$(dirname "$0")" && cd .. && pwd)
new_image="${COUSINS_MATTER_IMAGE:-$tag}"
v2_image="${V2_IMAGE:-ghcr.io/leolivier/cousins-matter:2.6.1}"

[ -f .env ] || error 1 "No .env file found in $(pwd)"
[ -f docker-compose.yml ] || error 1 "No docker-compose.yml found in $(pwd)"
[ -z "$(docker compose ps --quiet)" ] || error 1 "Cousins Matter containers are already running, stop them first"

echo "v2 image: $v2_image"
echo "v3 image: $new_image"

echo "starting the v2 instance on a fresh database..."
# The v2 image predates REDIS_PASSWORD and cannot authenticate. Override the
# value generated in .env for this phase only: the v3 phase below recreates
# redis with the password. (Shell env takes precedence over .env in Compose.)
REDIS_PASSWORD='' COUSINS_MATTER_IMAGE="$v2_image" docker compose up -d --wait --wait-timeout 120 || error 1 "the v2 instance failed to start"

echo "seeding legacy v2 data..."
docker cp "$script_dir/tests/seed_v2_data.py" "$CONTAINER_NAME":/tmp/seed_v2_data.py || error 1 "failed to copy the v2 seed script"
docker exec "$CONTAINER_NAME" python manage.py shell -c "exec(open('/tmp/seed_v2_data.py').read())" || error 1 "failed to seed v2 data"

echo "stopping v2 and starting v3 on the same database..."
docker compose down || error 1 "failed to stop the v2 instance"
COUSINS_MATTER_IMAGE="$new_image" docker compose up -d --wait --wait-timeout 180 --force-recreate || error 1 "the v3 instance failed to start after the upgrade"

docker exec "$CONTAINER_NAME" python manage.py migrate --check || error 1 "pending migrations after the upgrade"
docker cp "$script_dir/tests/check_after_upgrade_v2_v3.py" "$CONTAINER_NAME":/tmp/check_after_upgrade_v2_v3.py || error 1 "failed to copy the post-upgrade check script"
docker exec "$CONTAINER_NAME" python manage.py shell -c "exec(open('/tmp/check_after_upgrade_v2_v3.py').read())" || error 1 "post-upgrade checks failed"

docker compose down -v
echo "test v2 to v3 upgrade passed"
