SHELL := /bin/bash
DEPLOY := deploy
COMPOSE_PROD := docker compose --env-file $(DEPLOY)/.env -f $(DEPLOY)/docker-compose.yml -f $(DEPLOY)/generated/compose.apps.yml
COMPOSE_LOCAL := $(COMPOSE_PROD) -f $(DEPLOY)/docker-compose.local.yml

.PHONY: help render caddy-validate local local-down logs test prod-up prod-down prod-pull backup restore config

help:
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

render: ## Regenerate compose.apps.yml + apps.caddy from deploy/apps.yml
	python3 scripts/render_apps.py

config: render ## Validate the merged compose configuration
	$(COMPOSE_PROD) config --quiet && echo "prod compose: OK"
	$(COMPOSE_LOCAL) config --quiet && echo "local compose: OK"

caddy-validate: render ## Validate both Caddyfiles with the Caddy image (needs Docker)
	docker run --rm -e SITE_SCHEME=http -e BASE_DOMAIN=example.com -e PORTAL_HOST=beta.example.com -e ADMIN_HOST=admin.example.com \
	  -v $(PWD)/$(DEPLOY)/caddy/Caddyfile:/etc/caddy/Caddyfile:ro -v $(PWD)/$(DEPLOY)/generated/apps.caddy:/etc/caddy/apps.caddy:ro \
	  caddy:2-alpine caddy validate --config /etc/caddy/Caddyfile
	docker run --rm -e SITE_SCHEME=https -e BASE_DOMAIN=local.test -e PORTAL_HOST=beta.local.test -e ADMIN_HOST=admin.local.test \
	  -v $(PWD)/$(DEPLOY)/caddy/Caddyfile.local:/etc/caddy/Caddyfile:ro -v $(PWD)/$(DEPLOY)/generated/apps.caddy:/etc/caddy/apps.caddy:ro \
	  caddy:2-alpine caddy validate --config /etc/caddy/Caddyfile

local: render ## Start the full stack locally (Caddy on https://127.0.0.1, Mailpit, console OTP)
	@test -f $(DEPLOY)/.env || (cp $(DEPLOY)/.env.local.example $(DEPLOY)/.env && echo "created deploy/.env from local example")
	$(COMPOSE_LOCAL) up -d --build
	@echo "Portal:  https://beta.local.test   Admin: https://admin.local.test   Mailpit: http://127.0.0.1:8025"

local-down: ## Stop the local stack
	$(COMPOSE_LOCAL) down

logs: ## Tail logs
	$(COMPOSE_PROD) logs -f --tail=200

test: ## Run the portal test-suite
	cd portal && python3 -m pytest -q

prod-up: render ## Pull images and (re)start the production stack
	$(COMPOSE_PROD) pull
	$(COMPOSE_PROD) up -d --build --remove-orphans

prod-down: ## Stop the production stack
	$(COMPOSE_PROD) down

prod-pull: ## Pull latest images only
	$(COMPOSE_PROD) pull

backup: ## Snapshot the portal database
	./scripts/backup.sh

restore: ## Restore the portal database: make restore FILE=backups/portal-YYYYmmdd.db
	./scripts/restore.sh $(FILE)
