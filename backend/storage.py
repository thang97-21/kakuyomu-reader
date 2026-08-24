from __future__ import annotations

import json
import os
from abc import ABC, abstractmethod
from datetime import UTC, datetime
from typing import Any


class Storage(ABC):
    """Route-facing persistence contract; cloud SDK details do not leak past here."""

    @abstractmethod
    def list_series(self) -> list[dict[str, Any]]: ...
    @abstractmethod
    def get_series(self, series_id: str) -> dict[str, Any] | None: ...
    @abstractmethod
    def add_series(self, series: dict[str, Any]) -> dict[str, Any]: ...
    @abstractmethod
    def update_series_metadata(self, series_id: str, metadata: dict[str, str]) -> None: ...
    @abstractmethod
    def save_episode(self, episode: dict[str, Any]) -> None: ...
    @abstractmethod
    def list_episodes(self, series_id: str) -> list[dict[str, Any]]: ...
    @abstractmethod
    def get_episode(self, series_id: str, episode_id: str) -> dict[str, Any] | None: ...
    @abstractmethod
    def save_translation(self, series_id: str, episode_id: str, text: str) -> None: ...
    @abstractmethod
    def has_translation(self, series_id: str, episode_id: str) -> bool: ...
    @abstractmethod
    def get_progress(self, user_id: str, series_id: str) -> dict[str, Any] | None: ...
    @abstractmethod
    def set_progress(self, user_id: str, series_id: str, episode_id: str) -> None: ...
    @abstractmethod
    def get_config(self) -> dict[str, Any] | None: ...
    @abstractmethod
    def set_config(self, overrides: dict[str, Any]) -> None: ...
    @abstractmethod
    def get_conversation(self, series_id: str) -> dict[str, Any] | None: ...
    @abstractmethod
    def save_conversation(self, series_id: str, state: dict[str, Any], *, expected_version: int) -> int: ...


class ConversationConflict(RuntimeError):
    """Another Lambda committed the series transcript before this request."""


class MemoryStorage(Storage):
    """Test-only implementation. Production selects AWSStorage explicitly."""
    def __init__(self) -> None:
        self.series: dict[str, dict[str, Any]] = {}
        self.episodes: dict[tuple[str, str], dict[str, Any]] = {}
        self.progress: dict[tuple[str, str], dict[str, Any]] = {}
        self.config_override: dict[str, Any] = {}
        self.conversations: dict[str, tuple[int, dict[str, Any]]] = {}

    def list_series(self) -> list[dict[str, Any]]:
        return [self.get_series(key) for key in sorted(self.series)]
    def get_series(self, series_id: str) -> dict[str, Any] | None:
        series = self.series.get(series_id)
        if not series:
            return None
        result = dict(series)
        episodes = self.list_episodes(series_id)
        result["knownEpisodeIds"] = [e["episodeId"] for e in episodes]
        chapters: dict[str, dict[str, Any]] = {}
        for episode in episodes:
            raw = episode.get("chapterRaw")
            if raw:
                chapter = chapters.setdefault(raw, {"chapterId": raw, "titleRaw": raw, "order": len(chapters) + 1, "episodeIds": []})
                chapter["episodeIds"].append(episode["episodeId"])
        result["chapters"] = list(chapters.values()) or None
        return result
    def add_series(self, series: dict[str, Any]) -> dict[str, Any]:
        self.series.setdefault(series["id"], dict(series))
        return self.get_series(series["id"]) or dict(series)
    def update_series_metadata(self, series_id: str, metadata: dict[str, str]) -> None:
        self.series[series_id].update(metadata)
        self.series[series_id]["status"] = "active"
    def save_episode(self, episode: dict[str, Any]) -> None:
        key = (episode["seriesId"], episode["episodeId"])
        current = self.episodes.get(key, {})
        self.episodes[key] = {**current, **episode}
    def list_episodes(self, series_id: str) -> list[dict[str, Any]]:
        return sorted((dict(value) for (sid, _), value in self.episodes.items() if sid == series_id), key=lambda item: (item["order"], item["episodeId"]))
    def get_episode(self, series_id: str, episode_id: str) -> dict[str, Any] | None:
        value = self.episodes.get((series_id, episode_id))
        return dict(value) if value else None
    def save_translation(self, series_id: str, episode_id: str, text: str) -> None:
        self.episodes[(series_id, episode_id)]["translatedText"] = text
    def has_translation(self, series_id: str, episode_id: str) -> bool:
        return bool(self.episodes.get((series_id, episode_id), {}).get("translatedText"))
    def get_progress(self, user_id: str, series_id: str) -> dict[str, Any] | None:
        return self.progress.get((user_id, series_id))
    def set_progress(self, user_id: str, series_id: str, episode_id: str) -> None:
        self.progress[(user_id, series_id)] = {"lastReadEpisodeId": episode_id}
    def get_config(self) -> dict[str, Any] | None:
        return dict(self.config_override) if self.config_override else None
    def set_config(self, overrides: dict[str, Any]) -> None:
        self.config_override = dict(overrides)
    def get_conversation(self, series_id: str) -> dict[str, Any] | None:
        value = self.conversations.get(series_id)
        if not value:
            return None
        version, state = value
        return {"version": version, "state": json.loads(json.dumps(state))}
    def save_conversation(self, series_id: str, state: dict[str, Any], *, expected_version: int) -> int:
        current = self.conversations.get(series_id)
        version = current[0] if current else 0
        if version != expected_version:
            raise ConversationConflict(series_id)
        next_version = version + 1
        self.conversations[series_id] = (next_version, json.loads(json.dumps(state)))
        return next_version


class AWSStorage(Storage):
    """DynamoDB registry/progress plus private S3-backed Markdown."""
    def __init__(self) -> None:
        import boto3
        self.table_name = os.environ["READER_DYNAMODB_TABLE"]
        self.bucket = os.environ["READER_S3_BUCKET"]
        self.table = boto3.resource("dynamodb").Table(self.table_name)
        self.s3 = boto3.client("s3")

    @staticmethod
    def _series_key(series_id: str) -> dict[str, str]: return {"PK": f"SERIES#{series_id}", "SK": "METADATA"}
    @staticmethod
    def _episode_key(series_id: str, episode_id: str) -> dict[str, str]: return {"PK": f"SERIES#{series_id}", "SK": f"EPISODE#{episode_id}"}
    @staticmethod
    def _conversation_key(series_id: str) -> dict[str, str]: return {"PK": f"SERIES#{series_id}", "SK": "CONVERSATION"}
    @staticmethod
    def _blob_name(series_id: str, episode_id: str, kind: str) -> str: return f"episodes/{series_id}/{episode_id}/{kind}.md"
    @staticmethod
    def _payload(item: dict[str, Any]) -> dict[str, Any]: return json.loads(item["payload"])
    def _put(self, key: dict[str, str], entity_type: str, payload: dict[str, Any]) -> None:
        self.table.put_item(Item={**key, "entityType": entity_type, "payload": json.dumps(payload, ensure_ascii=False)})
    def list_series(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []; kwargs: dict[str, Any] = {"FilterExpression": "entityType = :type", "ExpressionAttributeValues": {":type": "series"}}
        while True:
            page = self.table.scan(**kwargs); rows.extend(page.get("Items", []))
            if "LastEvaluatedKey" not in page: break
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        return [self.get_series(self._payload(row)["id"]) for row in rows]
    def get_series(self, series_id: str) -> dict[str, Any] | None:
        item = self.table.get_item(Key=self._series_key(series_id)).get("Item")
        if not item: return None
        result = self._payload(item); episodes = self.list_episodes(series_id); result["knownEpisodeIds"] = [e["episodeId"] for e in episodes]
        chapters: dict[str, dict[str, Any]] = {}
        for episode in episodes:
            if raw := episode.get("chapterRaw"):
                chapter = chapters.setdefault(raw, {"chapterId": raw, "titleRaw": raw, "order": len(chapters) + 1, "episodeIds": []}); chapter["episodeIds"].append(episode["episodeId"])
        result["chapters"] = list(chapters.values()) or None; return result
    def add_series(self, series: dict[str, Any]) -> dict[str, Any]:
        return self.get_series(series["id"]) or (self._put(self._series_key(series["id"]), "series", series) or self.get_series(series["id"]))
    def update_series_metadata(self, series_id: str, metadata: dict[str, str]) -> None:
        series = self.get_series(series_id)
        if series is None: raise KeyError(series_id)
        series.update(metadata); series["status"] = "active"; self._put(self._series_key(series_id), "series", series)
    def save_episode(self, episode: dict[str, Any]) -> None:
        raw = episode["rawText"]; metadata = {key: value for key, value in episode.items() if key != "rawText"}
        self.s3.put_object(Bucket=self.bucket, Key=self._blob_name(episode["seriesId"], episode["episodeId"], "raw"), Body=raw.encode("utf-8"), ContentType="text/markdown; charset=utf-8")
        self._put(self._episode_key(episode["seriesId"], episode["episodeId"]), "episode", metadata)
    def list_episodes(self, series_id: str) -> list[dict[str, Any]]:
        rows = self.table.query(KeyConditionExpression="PK = :pk AND begins_with(SK, :prefix)", ExpressionAttributeValues={":pk": f"SERIES#{series_id}", ":prefix": "EPISODE#"}).get("Items", [])
        return sorted((self._payload(row) for row in rows), key=lambda item: (item["order"], item["episodeId"]))
    def get_episode(self, series_id: str, episode_id: str) -> dict[str, Any] | None:
        from botocore.exceptions import ClientError
        item = self.table.get_item(Key=self._episode_key(series_id, episode_id)).get("Item")
        if not item: return None
        data = self._payload(item)
        for kind, key in (("raw", "rawText"), ("translated", "translatedText")):
            try: data[key] = self.s3.get_object(Bucket=self.bucket, Key=self._blob_name(series_id, episode_id, kind))["Body"].read().decode("utf-8")
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") not in {"NoSuchKey", "404"} or kind == "raw":
                    raise
                data[key] = None
        return data
    def save_translation(self, series_id: str, episode_id: str, text: str) -> None:
        self.s3.put_object(Bucket=self.bucket, Key=self._blob_name(series_id, episode_id, "translated"), Body=text.encode("utf-8"), ContentType="text/markdown; charset=utf-8")
    def has_translation(self, series_id: str, episode_id: str) -> bool:
        # head_object, not get_episode: the sweep calls this once per untranslated
        # candidate on every scheduled run, forever. Pulling the full rawText/
        # translatedText bodies just to check a flag is fine for a one-shot page
        # view (list_episodes already does that); it is not fine to repeat every
        # five minutes for the same already-translated prefix of a 100+ episode
        # backlog. A HEAD costs a round trip, never a body transfer.
        from botocore.exceptions import ClientError
        try:
            self.s3.head_object(Bucket=self.bucket, Key=self._blob_name(series_id, episode_id, "translated"))
            return True
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {"NoSuchKey", "404"}:
                return False
            raise
    def get_progress(self, user_id: str, series_id: str) -> dict[str, Any] | None:
        item = self.table.get_item(Key={"PK": f"USER#{user_id}", "SK": f"PROGRESS#{series_id}"}).get("Item"); return self._payload(item) if item else None
    def set_progress(self, user_id: str, series_id: str, episode_id: str) -> None:
        self._put({"PK": f"USER#{user_id}", "SK": f"PROGRESS#{series_id}"}, "progress", {"lastReadEpisodeId": episode_id, "updatedAt": datetime.now(UTC).isoformat()})
    def get_config(self) -> dict[str, Any] | None:
        item = self.table.get_item(Key={"PK": "CONFIG", "SK": "CURRENT"}).get("Item"); return self._payload(item) if item else None
    def set_config(self, overrides: dict[str, Any]) -> None:
        self._put({"PK": "CONFIG", "SK": "CURRENT"}, "config", overrides)
    def get_conversation(self, series_id: str) -> dict[str, Any] | None:
        from botocore.exceptions import ClientError
        item = self.table.get_item(Key=self._conversation_key(series_id)).get("Item")
        if not item:
            return None
        meta = self._payload(item)
        try:
            body = self.s3.get_object(Bucket=self.bucket, Key=meta["objectKey"])["Body"].read().decode("utf-8")
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {"NoSuchKey", "404"}:
                return None
            raise
        return {"version": int(item.get("version", 0) or 0), "state": json.loads(body)}
    def save_conversation(self, series_id: str, state: dict[str, Any], *, expected_version: int) -> int:
        from botocore.exceptions import ClientError
        next_version = expected_version + 1
        object_key = f"conversations/{series_id}/state-{next_version}.json"
        self.s3.put_object(Bucket=self.bucket, Key=object_key, Body=json.dumps(state, ensure_ascii=False).encode("utf-8"), ContentType="application/json; charset=utf-8")
        write = {
            "Item": {**self._conversation_key(series_id), "entityType": "conversation", "version": next_version, "payload": json.dumps({"objectKey": object_key}, ensure_ascii=False)},
            "ConditionExpression": "attribute_not_exists(PK)" if expected_version == 0 else "#version = :expected",
        }
        if expected_version != 0:
            write["ExpressionAttributeNames"] = {"#version": "version"}
            write["ExpressionAttributeValues"] = {":expected": expected_version}
        try:
            self.table.put_item(**write)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise ConversationConflict(series_id) from exc
            raise
        return next_version
