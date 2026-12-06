"""No-prompt ACP model admission in the benchmark's actual OS sandbox."""

from .live_runner import ROOT, Role, Stage, prepare_suite, atomically
from expansion_audit import verify_models


def probe():
    verify_models()
    stage = Stage(prepare_suite(None, False), "admission", ROOT / "work_views/expansion/C1/public_task")
    role = stage.role("lead", "Devin", timeout=90)
    try:
        role.start_devin()
        receipt = {"verified": True, "model": role.model_receipt}
    except (OSError, ValueError, RuntimeError, TimeoutError) as exc:
        receipt = {"verified": False, "error": str(exc)[:400]}
    finally:
        role.close()
    receipt.update(stage=str(stage.path), prompt_count=0)
    atomically(ROOT / "out/expansion_audit/devin_admission.json", receipt)
    return receipt


if __name__ == "__main__":
    print(probe())
