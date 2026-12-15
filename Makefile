MODULES := platform data gateway-models mcp agent observability
FRAGMENTS := $(foreach module,$(MODULES),modules/$(module)/compose.yaml)
AVAILABLE := $(wildcard $(FRAGMENTS))
COMPOSE := docker compose -p vin-day28 -f compose.yaml

CORE := $(COMPOSE) -f modules/platform/compose.yaml

.PHONY: help init-env config config-all core-up test-core
help:
	@echo "make core-up     Khởi động Postgres, MinIO và Qdrant"
	@echo "make test-core   Kiểm tra P1 trên project tạm"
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

core-up: init-env
	$(CORE) up -d --build --wait --wait-timeout 120 postgres minio qdrant
	$(CORE) exec -T minio sh -e < modules/platform/scripts/init-buckets.sh

test-core:
	@bash modules/platform/tests/test-core.sh
