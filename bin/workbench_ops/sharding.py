"""Stable cross-machine routing; Python's randomized hash is never used."""
import hashlib


def coupling_key(item: dict) -> str:
    for field in ("scc_id", "work_bundle", "coupling_group", "demand_id"):
        value = str(item.get(field) or "").strip()
        if value:
            return value
    raise ValueError("Demand requires a coupling key or demand_id")


def _validate_shard(shard_index, total_shards):
    if isinstance(total_shards, bool) or not isinstance(total_shards, int) or total_shards < 1:
        raise ValueError("total_shards must be an integer >= 1")
    if isinstance(shard_index, bool) or not isinstance(shard_index, int) or not 0 <= shard_index < total_shards:
        raise ValueError("shard_index must satisfy 0 <= shard_index < total_shards")


def assign_shard(key: str, total_shards: int) -> int:
    _validate_shard(0, total_shards)
    if not isinstance(key, str) or not key:
        raise ValueError("Shard key must be a non-empty string")
    return int.from_bytes(hashlib.sha256(key.encode("utf-8")).digest(), "big") % total_shards


def is_in_shard(item: dict, *, shard_index: int, total_shards: int) -> bool:
    _validate_shard(shard_index, total_shards)
    return assign_shard(coupling_key(item), total_shards) == shard_index


def filter_shard_demands(items: list[dict], *, shard_index: int, total_shards: int) -> list[dict]:
    _validate_shard(shard_index, total_shards)
    return [item for item in items if is_in_shard(item, shard_index=shard_index, total_shards=total_shards)]
