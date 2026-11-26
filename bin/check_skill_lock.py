"""Verify the Skill files shipped with this checkout."""

from pathlib import Path

from lca_gate import skill_binding


def main():
    root = Path(__file__).resolve().parents[1]
    result = skill_binding(root)
    if result["status"] != "lock_verified":
        paths = ", ".join(result.get("mismatched_files", []))
        raise SystemExit(f"Skill lock {result['status']}: {paths}")
    print(f"Verified {result['verified_files']} locked Skill files.")


if __name__ == "__main__":
    main()
