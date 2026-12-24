.PHONY: build push-image run cpmsg mkmsg up down clean ps logs stop up4run help h u4r test test-mt mig mkmig cover minify shell install-hooks backup
.EXPORT_ALL_VARIABLES:
ENVIRONMENT ?= development
RUN = uv run
PYTHON = $(RUN) python
MANAGE = $(PYTHON) manage.py
COVERAGE = $(RUN) coverage
COMPOSE = docker compose

help h:
	@echo "Available targets:"
	@echo "  help, h: Show this help"
	@echo "  build [c=container_name] [t=tag]: Build the docker image. Default tag is current branch, default container name is cousins-matter"
	@echo "  push-image [t=tag ...]: Build the multiplatform (amd64+arm64) docker image and push it to ghcr.io. Default tag is sha-<short sha>"
	@echo "  run: Run the application outside of docker (supposes postgres, redis and qcluster are running)"
	@echo "  up [c=container_name]: Start the application with docker"
	@echo "  up4run, u4r: Start the docker containers for postgres, redis and qcluster, so you can use run afterwards"
	@echo "  down [c=container_name]: Stop the docker container(s)"
	@echo "  clean: Stop the docker container(s) and remove volumes"
	@echo "  ps [c=container_name]: List the running container(s)"
	@echo "  logs [c=container_name]: Show the logs of the application or the container"
	@echo "  stop [c=container_name]: Stop the application or the container"
	@echo "  mkmsg a=application: cd to \"application\" and make messages"
	@echo "  cpmsg a=application: cd to \"application\" and compile messages"
	@echo "  checkmsg: checks that all messages in .po files are translated whatever the language and that no fuzzy translation remains. Supposes 'make mkmsg' done before"
	@echo "  mkmig: create a migration"
	@echo "  mig: migrate the database"
	@echo "  test [t=test_name]: run test(s)"
	@echo "  test-mt [t=test_name]: run test(s) with MULTI_TENANT_ENABLED=True (as CI does)"
	@echo "  test-ui [o=test_options]: run automated UI test(s) with playwright"
	@echo "  cover [a=application] [co=coverage_options] [to=test_options]: run test(s) with coverage. Default is all applications. If an application is given, the coverage result is stored in .coverage.<application>."
	@echo "  minify [a=application]: minify the css and js files of an application. Default is all applications."
	@echo "  shell: Run a django shell in devt mode"
	@echo "  check: Run ruff checks, uv audit vuln scan and bandit security checks. Bandit results are stored in bandit.out"
	@echo "  count: Count lines of code using cloc (which must be installed, eg via sudo apt-get install cloc)"
	@echo "  backup: Dump, verify and prune the database from the host (manage_cousins_matter.py backup)"

build:
	ref=$$(git rev-parse --abbrev-ref HEAD 2>/dev/null); \
	ref="$${ref:-local}"; \
	t="$${t:-$$ref}"; \
	c="$${c:-cousins-matter}"; \
	docker build --pull -t "$$c:$$t" .

push-image:
	./scripts/dev/build_push_multiarch.sh $(t)

run:
	$(MANAGE) runserver

up:
	ENVIRONMENT="docker-devt" $(COMPOSE) up -d $(c)

up4run u4r:
	ENVIRONMENT="docker-devt" $(COMPOSE) up -d postgres redis qcluster

down:
	$(COMPOSE) down $(c)

clean:
	$(COMPOSE) down --volumes

ps:
	$(COMPOSE) ps $(c)

logs:
	$(COMPOSE) logs $(c)

stop:
	$(COMPOSE) stop $(c)

cpmsg:
	cd "$(a)" && $(RUN) ../manage.py compilemessages

mkmsg:
	cd "$(a)" && $(RUN) ../manage.py makemessages -a

test:
	ENVIRONMENT="test" $(MANAGE) test --exclude-tag=ui $(t) $(o)

# CI runs the suite with MULTI_TENANT_ENABLED=True: feature-gated modules
# (e.g. tenants/tests/tests_feature_on.py) only execute in that mode.
test-mt:
	MULTI_TENANT_ENABLED="True" ENVIRONMENT="test" $(MANAGE) test --exclude-tag=ui $(t) $(o)

check-docs:
	ENVIRONMENT="test" $(MANAGE) check_okf docs

backup:
	./scripts/manage_cousins_matter.py backup

test-ui:
	ENVIRONMENT="test" $(MANAGE) test --tag=ui $(t) $(o)

cover:
	source="$${a:-.}"; \
	df=".coverage$${a:+.$$a}"; \
	ENVIRONMENT="test" $(COVERAGE) run --source="$$source" --data-file="$$df" $(co) $(MANAGE) test $${a:+"$$a"} $(to); \
	$(COVERAGE) report --data-file="$$df"

DOCKER_INSTALL_TEST = docker build --pull -t cousins-matter:local .; \
	$(COMPOSE) down cousins-matter qcluster; \
    ENVIRONMENT="docker-test" $(COMPOSE) -f docker-compose.yml -f docker-compose.ci.yml up -d; \
    docker exec -u root cousins-matter pip install uv; \
    docker exec -u root cousins-matter uv sync --dev;

DOCKER_RUN_TEST = docker exec -it cousins-matter python manage.py test

dtest:
	$(DOCKER_INSTALL_TEST)
	$(DOCKER_RUN_TEST) $(t) $(o)

dtest-ui:
	$(DOCKER_INSTALL_TEST)
	docker exec -u root cousins-matter apt-get update
	docker exec -u root cousins-matter python -m playwright install-deps chromium
	docker exec cousins-matter python -m playwright install chromium
	$(DOCKER_RUN_TEST) --tag=ui $(t) $(o)

mig:
	POSTGRES_AS_OWNER=1 $(MANAGE) migrate

mkmig:
	$(MANAGE) makemigrations

minify:
	app="$(a)"; \
	if [ -z "$$app" ]; then app="."; fi; \
	$(PYTHON) scripts/dev/minify.py $$app

check:
	$(RUN) pre-commit run --all-files
	# Same env as the CI lint job: Django settings must import without a local
	# .env or production secrets (mypy only type-checks, it never connects).
	ENVIRONMENT=development SECRET_KEY=ci-dummy POSTGRES_PASSWORD=ci-dummy $(RUN) mypy .
	# The optional 'ai' group (headroom-ai) is neither installed nor shipped;
	# its orjson advisories have no fix and would fail every audit.
	# pillow 13.0.0 has an advisory with no fix yet; the flag expires once a fixed release exists.
	uv audit --no-group ai --ignore-until-fixed GHSA-rr9w-vmjp-9cg9
	ENVIRONMENT="test" $(MANAGE) check_okf docs

install-hooks:
	$(RUN) pre-commit install

shell:
	$(MANAGE) shell

count:
	if [ ! command -v cloc >/dev/null 2>&1 ]; then echo "cloc is not installed"; exit 1; fi
	cloc . -vcs git --exclude-dir=node_modules,.venv,venv,migrations,staticfiles,vendor,dist,build --exclude-ext=min.js,min.css

checkmsg:
	find . \( -path ./.venv -o -path ./.claude -o -path '*/locale/en' -o -path '*/locale/en*' \) -prune -o -name '*.po' -print0   | \
	  xargs -0 -r -n1 sh -c 'msgattrib --untranslated --no-obsolete "$$0"; msgattrib --only-fuzzy --no-obsolete "$$0"'
