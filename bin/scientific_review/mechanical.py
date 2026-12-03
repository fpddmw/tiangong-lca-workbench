"""Run the existing offline delivery checks on the exact proposed package."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import harness_tasks as tasks
from dataset_checks.content_hygiene import check_native_dataset_hygiene
from dataset_checks.references import reference_body, reference_rows
from workspace_files import sha256_file


def check(root, artifacts, references, cache):
    import check_package_closure as gate

    candidates, issues = [], []
    for ref in artifacts:
        path = Path(tasks.evidence_ref(root, ref)['path'])
        if path.suffix.lower() not in ('.json', '.jsonl'):
            continue
        for row in reference_rows(path):
            identity, body = reference_body(row)
            if identity and body:
                candidates.append((identity, ref['id'], body))
            elif identity:
                issues.append({'code':'invalid-dataset-identity','path':ref['id'],'detail':identity})
    if not candidates and not issues:
        issues.append({'code':'delivery-candidate-required','path':'.',
                       'detail':'Select the canonical delivery candidates or select a scoped scientific review kind.'})
    kinds = {identity[0] for identity, _, _ in candidates}
    standard = kinds & {'process','flow','lifecyclemodel'}
    overlay = gate.resolve_overlay_path(gate.ROOT)
    inputs = []
    if standard:
        policy_path = gate.ROOT / '.control/policy.json'
        policy = json.loads(policy_path.read_bytes())
        protection = next(p for p in policy['reference_data_protection']['active_packages'] if p['id'] == 'EF-3.1-2-2026')
        inputs = [policy_path, overlay, *(gate.ROOT / name for name in (
            gate.DEFAULT_CATALOG_REL, gate.DEFAULT_EXCLUSIONS_REL, gate.DEFAULT_NEW_FLOWS_REL, gate.DEFAULT_POISONED_REL,
            gate.DEFAULT_MANIFEST_REL, protection['local_exclusion_families_path']))]
    key = tasks._json([artifacts,references,[(str(path),sha256_file(path) if path.is_file() else None) for path in inputs]])
    if key in cache:
        return cache[key]
    for identity, label, body in candidates:
        if identity[0] not in standard:
            issues.extend(check_native_dataset_hygiene(body, label))
    if standard:
        with TemporaryDirectory(prefix='review-closure-') as temporary:
            package = Path(temporary)
            names = {}
            for index, (identity, label, body) in enumerate(candidates):
                if identity[0] in standard:
                    name = str(index) + '.json'
                    names[name] = label
                    (package / name).write_text(tasks._json(body), encoding='utf-8')
            reference_paths = [Path(tasks.evidence_ref(root, ref)['path']) for ref in references]
            report = gate.check_package_closure(package, flow_only=standard == {'flow'},
                reference_documents_paths=reference_paths, overlay_path=overlay)
            issues.extend({**issue, 'path':names.get(issue['path'], issue['path'])} for issue in report['issues'])
    result = {'ok':not issues,'issues':issues,'candidate_hashes':[ref['sha256'] for ref in artifacts],
              'reference_hashes':[ref['sha256'] for ref in references]}
    cache[key] = result
    return result
