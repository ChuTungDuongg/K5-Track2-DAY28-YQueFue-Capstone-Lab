MODULES := platform data gateway-models mcp agent observability
FRAGMENTS := $(foreach module,$(MODULES),modules/$(module)/compose.yaml)
AVAILABLE := $(wildcard $(FRAGMENTS))
COMPOSE := docker compose -p vin-day28 -f compose.yaml

.PHONY: help init-env config config-all
help:
	@echo "make init-env    Tạo hoặc bổ sung secret cục bộ"
	@echo "make config      Kiểm tra Compose với các module hiện có"
	@echo "make config-all  Kiểm tra đủ sáu fragment"

init-env:
	python3 modules/platform/scripts/init-env.py

config:
	@echo "Fragment còn thiếu: $(filter-out $(AVAILABLE),$(FRAGMENTS))"
	$(COMPOSE) $(addprefix -f ,$(AVAILABLE)) config --quiet

config-all:
	$(COMPOSE) $(addprefix -f ,$(FRAGMENTS)) config --quiet
