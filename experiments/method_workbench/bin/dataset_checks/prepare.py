"""Compact canonical TIDAS projections with source JSON Pointers (RFC 6901)."""
import argparse
import hashlib
import json
from pathlib import Path

from execution_lease import atomic_json

DATASETS = {"processDataSet": "processInformation", "flowDataSet": "flowInformation",
            "sourceDataSet": "sourceInformation"}


def _pointer(parts):
    return "/" + "/".join(str(p).replace("~", "~0").replace("/", "~1") for p in parts)


def _find(obj, key):
    if isinstance(obj, dict):
        for name, value in obj.items():
            if name.split(":")[-1] == key:
                return name, value
    return None, None


def project_tidas_dataset(dataset: dict) -> tuple[dict, dict[str, str]]:
    if not isinstance(dataset, dict):
        raise ValueError("TIDAS candidate must be an object")
    roots = [key for key in DATASETS if key in dataset]
    if len(roots) != 1 or not isinstance(dataset[roots[0]], dict):
        raise ValueError("Expected one canonical processDataSet, flowDataSet or sourceDataSet")
    kind = roots[0]
    body = dataset[kind]
    info_key = DATASETS[kind]
    info = body.get(info_key, {})
    ds_key, ds_info = _find(info, "dataSetInformation")
    info_path = [kind, info_key, ds_key or "dataSetInformation"]
    projection, field_map = {"dataset_type": kind}, {"/dataset_type": _pointer([kind])}

    def copy(value, target, source):
        field_map[_pointer(target)] = _pointer(source)
        if isinstance(value, dict):
            return {k: copy(v, [*target, k], [*source, k]) for k, v in value.items()}
        if isinstance(value, list):
            return [copy(v, [*target, i], [*source, i]) for i, v in enumerate(value)]
        return value

    def pick(obj, key, target, source):
        name, value = _find(obj, key)
        if name is not None:
            projection[target] = copy(value, [target], [*source, name])

    pick(ds_info, "UUID", "uuid", info_path)
    for container, path in ((body.get("administrativeInformation", {}).get("publicationAndOwnership", {}),
                             [kind, "administrativeInformation", "publicationAndOwnership"]),
                            (ds_info, info_path)):
        if "version" not in projection:
            pick(container, "dataSetVersion", "version", path)
    for key, short in (("name", "name"), ("classificationInformation", "classification")):
        pick(ds_info, key, short, info_path)
    if "name" not in projection:
        pick(ds_info, "shortName", "name", info_path)
    for key in ("geography", "time", "quantitativeReference"):
        pick(info, key, key, [kind, info_key])
    pick(body, "flowProperties", "flowProperties", [kind])
    # Bilingual text lengths retain the exact text-node pointer, not an invented
    # canonical 'length' property. Names retain their full scientific meaning.
    lengths = {}

    def text_lengths(value, short, source):
        if isinstance(value, str):
            lengths[_pointer(short)] = len(value)
            field_map[_pointer(["text_lengths", _pointer(short)])] = _pointer(source)
        elif isinstance(value, dict):
            for key, child in value.items():
                if not key.startswith("@"):
                    text_lengths(child, [*short, key], [*source, key])
        elif isinstance(value, list):
            for i, child in enumerate(value):
                text_lengths(child, [*short, i], [*source, i])

    for key in ("name", "shortName", "generalComment"):
        name, value = _find(ds_info, key)
        if name is not None:
            text_lengths(value, [key], [*info_path, name])
    projection["text_lengths"] = lengths
    exchange_key, exchanges = _find(body.get("exchanges", {}), "exchange")
    if exchange_key is not None:
        rows = exchanges if isinstance(exchanges, list) else [exchanges]
        projection["exchanges"] = []
        for i, row in enumerate(rows):
            path = [kind, "exchanges", exchange_key] + ([i] if isinstance(exchanges, list) else [])
            compact = {}
            if not isinstance(row, dict):
                raise ValueError("Canonical exchange must be an object")
            for key, value in row.items():
                local = key.split(":")[-1]
                if local in ("@dataSetInternalID", "exchangeDirection", "meanAmount", "resultingAmount",
                             "unit", "unitName", "referenceToFlowDataSet", "allocations", "flowProperties",
                             "referenceToVariable", "referenceToUnitGroupDataSet"):
                    compact[local] = copy(value, ["exchanges", i, local], [*path, key])
            projection["exchanges"].append(compact)
    return projection, field_map


def _inside(directory: Path, path: Path) -> Path:
    resolved = (directory / path).resolve()
    if not resolved.is_relative_to(directory):
        raise ValueError("Review artifacts must remain within the run directory")
    return resolved


def prepare_review_bundle(run_dir: Path, candidate_paths: list[Path], *, output_dir: Path | None = None) -> dict:
    run_dir = Path(run_dir).resolve()
    directory = _inside(run_dir, output_dir if output_dir is not None else Path("input"))
    outputs = [directory / name for name in ("compact-candidates.json", "field-map.json")]
    if any(path.is_symlink() for path in outputs):
        raise ValueError("Review sidecar destinations must be regular paths without aliases")
    paths = [_inside(run_dir, Path(raw)) for raw in candidate_paths]
    if not paths or any(path in outputs for path in paths):
        raise ValueError("Select original candidate files distinct from the sidecars")
    unique_names = len({path.name for path in paths}) == len(paths)
    candidates, maps = [], {}
    for path in paths:
        relative = path.relative_to(run_dir).as_posix()
        name = path.name if unique_names else relative
        if name in maps:
            continue
        payload = path.read_bytes()
        projection, mapping = project_tidas_dataset(json.loads(payload))
        candidates.append({"file": name, "source_path": relative, "sha256": hashlib.sha256(payload).hexdigest(),
                           "projection": projection})
        maps[name] = mapping
    bundle = {"candidates": candidates}
    atomic_json(outputs[0], bundle)
    atomic_json(outputs[1], maps)
    return bundle


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("candidates", type=Path, nargs="+")
    args = parser.parse_args(argv)
    root = args.run_dir.resolve()
    paths = [path.resolve() if path.resolve().is_relative_to(root) and path.is_file() else path
             for path in args.candidates]
    try:
        result = prepare_review_bundle(root, paths)
    except (OSError, ValueError, TypeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
