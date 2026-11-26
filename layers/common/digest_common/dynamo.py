"""Wrapper fino sobre la tabla DynamoDB single-table (pk/sk)."""
import time
from typing import Any, Optional

import boto3

from . import config

_table = None


def _get_table():
    global _table
    if _table is None:
        _table = boto3.resource("dynamodb").Table(config.TABLE_NAME)
    return _table


def ttl_from_now(days: int) -> int:
    return int(time.time()) + days * 86400


def ttl_from_now_seconds(seconds: int) -> int:
    return int(time.time()) + seconds


def get_item(pk: str, sk: str) -> Optional[dict[str, Any]]:
    resp = _get_table().get_item(Key={"pk": pk, "sk": sk})
    return resp.get("Item")


def put_item(
    pk: str,
    sk: str,
    attrs: Optional[dict[str, Any]] = None,
    ttl_days: Optional[int] = None,
    ttl_seconds: Optional[int] = None,
) -> None:
    item = {"pk": pk, "sk": sk, **(attrs or {})}
    if ttl_seconds is not None:
        item["ttl"] = ttl_from_now_seconds(ttl_seconds)
    elif ttl_days is not None:
        item["ttl"] = ttl_from_now(ttl_days)
    _get_table().put_item(Item=item)


def delete_item(pk: str, sk: str) -> None:
    _get_table().delete_item(Key={"pk": pk, "sk": sk})


def query_by_pk(pk: str, sk_prefix: Optional[str] = None) -> list[dict[str, Any]]:
    from boto3.dynamodb.conditions import Key

    condition = Key("pk").eq(pk)
    if sk_prefix:
        condition = condition & Key("sk").begins_with(sk_prefix)

    items: list[dict[str, Any]] = []
    kwargs = {"KeyConditionExpression": condition}
    while True:
        resp = _get_table().query(**kwargs)
        items.extend(resp.get("Items", []))
        if "LastEvaluatedKey" not in resp:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    return items
