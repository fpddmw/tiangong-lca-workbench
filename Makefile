PYTHON ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)
REPOSITORY_WORKERS ?= 4
PUBLIC_TESTS := test_repository test_setup_local test_demand test_efficiency_report test_lead_flexibility test_central_packages test_package_closure test_content_hygiene test_flow_registry_and_dag test_flow_tool test_check_upstream_updates test_harness_tasks test_context_hook test_agent_review test_review_revision test_harness_decisions test_env_run test_write_authority test_delivery_evidence test_identity_preflight test_persist_card test_worker_loop_and_lanes test_work_modes test_module_a_safety test_module_c_execution test_module_d_ops test_module_e_quality

.PHONY: check check-updates inventory test test-harness skills doctor demand

check:
	$(PYTHON) bin/repository.py check --workers $(REPOSITORY_WORKERS)
	$(MAKE) skills test PYTHON="$(PYTHON)"

check-updates:
	$(PYTHON) bin/check_upstream_updates.py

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
