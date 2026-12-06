"""Compact canonical TIDAS projections with source JSON Pointers (RFC 6901)."""
from pathlib import Path

from execution_lease import atomic_json
from ._common import inside, read_json, sha256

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
                             "unit", "referenceToFlowDataSet", "allocations", "flowProperties",
                             "referenceToVariable", "referenceToUnitGroupDataSet"):
                    compact[local] = copy(value, ["exchanges", i, local], [*path, key])
            projection["exchanges"].append(compact)
    return projection, field_map


def prepare_review_bundle(run_dir: Path, candidate_paths: list[Path]) -> dict:
    run_dir = Path(run_dir).resolve()
    directory = inside(run_dir, run_dir / "input")
    directory.mkdir(parents=True, exist_ok=True)
    candidates, maps = [], {}
    for raw in candidate_paths:
        path = inside(run_dir, raw)
        if path.name in maps:
            raise ValueError("Candidate basenames must be unique")
        projection, mapping = project_tidas_dataset(read_json(path))
        candidates.append({"file": path.name, "sha256": sha256(path.read_bytes()), "projection": projection})
        maps[path.name] = mapping
    bundle = {"candidates": candidates}
    atomic_json(inside(directory, directory / "compact-candidates.json"), bundle)
    atomic_json(inside(directory, directory / "field-map.json"), maps)
    return bundle
