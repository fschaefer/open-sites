.PHONY: init

init:  ## create .env with a random API key
	@if [ -f .env ]; then echo ".env exists, leaving it alone"; \
	else key=$$(openssl rand -hex 24); sed "s/^OPEN_SITES_API_KEY=.*/OPEN_SITES_API_KEY=$$key/" .env.example > .env; echo "wrote .env"; fi
