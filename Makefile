PYTHON ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)
REPOSITORY_WORKERS ?= 4
PUBLIC_TESTS := test_repository test_setup_local test_demand test_package_closure test_flow_registry_and_dag test_flow_tool test_lca_gate test_env_run test_utilities_launch test_persist_card test_redlines_and_sandbox test_pools_and_failover test_openai_responses_adapter test_host_agnostic_workflow

.PHONY: check inventory test test-harness skills doctor demand

check:
	$(PYTHON) bin/repository.py check --workers $(REPOSITORY_WORKERS)
	$(MAKE) skills test PYTHON="$(PYTHON)"

inventory:
	$(PYTHON) bin/repository.py files --workers $(REPOSITORY_WORKERS)

skills:
	$(PYTHON) bin/check_skill_lock.py

doctor:
	$(PYTHON) bin/setup_local.py --doctor

demand:
	$(PYTHON) bin/demand.py summary

test:
	PYTHONPATH=bin:tests $(PYTHON) -m unittest $(PUBLIC_TESTS)

test-harness:
	PYTHONPATH=bin:tests $(PYTHON) -m unittest discover -s tests
