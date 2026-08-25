from __future__ import annotations

import json
import os
from abc import ABC, abstractmethod
from datetime import UTC, datetime
from typing import Any

try:  # Lambda deploys backend/ as the package root.
    from title_format import format_chapter_title
    from normalization import normalize_series_index, sort_numbered
except ModuleNotFoundError:  # Repository-root tests retain normal package imports.
    from backend.title_format import format_chapter_title
    from backend.normalization import normalize_series_index, sort_numbered


class Storage(ABC):
    """Route-facing persistence contract; cloud SDK details do not leak past here."""

    @abstractmethod
    def list_series(self) -> list[dict[str, Any]]: ...
    @abstractmethod
    def get_series(self, series_id: str) -> dict[str, Any] | None: ...
    @abstractmethod
    def add_series(self, series: dict[str, Any]) -> dict[str, Any]: ...
    @abstractmethod
    def delete_series(self, series_id: str) -> None: ...
    @abstractmethod
    def update_series_metadata(self, series_id: str, metadata: dict[str, str]) -> None: ...
    @abstractmethod
    def update_series_publication(self, series_id: str, publication: dict[str, Any]) -> None: ...
    @abstractmethod
    def record_sync(self, series_id: str, *, synced_at: str, kakuyomu_updated_at: str | None) -> None: ...
    @abstractmethod
    def save_episode(self, episode: dict[str, Any]) -> None: ...
    @abstractmethod
    def list_episodes(self, series_id: str) -> list[dict[str, Any]]: ...
    @abstractmethod
    def get_episode(self, series_id: str, episode_id: str) -> dict[str, Any] | None: ...
    @abstractmethod
    def save_translation(self, series_id: str, episode_id: str, text: str, html: str | None = None) -> None: ...
    @abstractmethod
    def reset_conversation(self, series_id: str) -> None: ...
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
        self.translation_jobs: dict[tuple[str, str], dict[str, Any]] = {}

    def list_series(self) -> list[dict[str, Any]]:
        return [self.get_series(key) for key in sorted(self.series)]
    def get_series(self, series_id: str) -> dict[str, Any] | None:
        series = self.series.get(series_id)
        if not series:
            return None
        return normalize_series_index(series, self.list_episodes(series_id))
    def add_series(self, series: dict[str, Any]) -> dict[str, Any]:
        self.series.setdefault(series["id"], dict(series))
        return self.get_series(series["id"]) or dict(series)
    def delete_series(self, series_id: str) -> None:
        self.series.pop(series_id, None)
        for key in [key for key in self.episodes if key[0] == series_id]:
            del self.episodes[key]
        for key in [key for key in self.progress if key[1] == series_id]:
            del self.progress[key]
        for key in [key for key in self.translation_jobs if key[0] == series_id]:
            del self.translation_jobs[key]
        self.conversations.pop(series_id, None)
    def update_series_metadata(self, series_id: str, metadata: dict[str, str]) -> None:
        self.series[series_id].update(metadata)
        self.series[series_id]["status"] = "active"
    def update_series_publication(self, series_id: str, publication: dict[str, Any]) -> None:
        self.series[series_id]["publication"] = publication
    def record_sync(self, series_id: str, *, synced_at: str, kakuyomu_updated_at: str | None) -> None:
        self.series[series_id]["lastSyncedAt"] = synced_at
        if kakuyomu_updated_at:
            self.series[series_id]["lastKakuyomuUpdateAt"] = kakuyomu_updated_at
    def save_episode(self, episode: dict[str, Any]) -> None:
        key = (episode["seriesId"], episode["episodeId"])
        current = self.episodes.get(key, {})
        self.episodes[key] = {**current, **episode}
    def list_episodes(self, series_id: str) -> list[dict[str, Any]]:
        return sort_numbered(dict(value) for (sid, _), value in self.episodes.items() if sid == series_id)
    def get_episode(self, series_id: str, episode_id: str) -> dict[str, Any] | None:
        value = self.episodes.get((series_id, episode_id))
        return dict(value) if value else None
    def save_translation(self, series_id: str, episode_id: str, text: str, html: str | None = None) -> None:
        self.episodes[(series_id, episode_id)]["translatedText"] = text
        self.episodes[(series_id, episode_id)]["translatedHtml"] = html
    def reset_conversation(self, series_id: str) -> None:
        self.conversations.pop(series_id, None)
    def has_translation(self, series_id: str, episode_id: str) -> bool:
        return bool(self.episodes.get((series_id, episode_id), {}).get("translatedText"))
    def get_translation_job(self, series_id: str, episode_id: str) -> dict[str, Any] | None:
        job = self.translation_jobs.get((series_id, episode_id))
        return dict(job) if job else None
    def create_translation_job(self, series_id: str, episode_id: str, *, force: bool) -> tuple[dict[str, Any], bool]:
        import uuid
        key = (series_id, episode_id); current = self.translation_jobs.get(key)
        if current and current["status"] not in {"failed", "completed"}: return dict(current), False
        job = {"jobId": uuid.uuid4().hex, "status": "queued", "force": force, "createdAt": datetime.now(UTC).isoformat()}
        self.translation_jobs[key] = job; return dict(job), True
    def claim_translation_job(self, series_id: str, episode_id: str, job_id: str) -> bool:
        job = self.translation_jobs.get((series_id, episode_id))
        if not job or job["jobId"] != job_id or job["status"] not in {"queued", "failed"}: return False
        job["status"] = "running"; return True
    def complete_translation_job(self, series_id: str, episode_id: str, job_id: str) -> None:
        if (job := self.translation_jobs.get((series_id, episode_id))) and job["jobId"] == job_id: job["status"] = "completed"
    def fail_translation_job(self, series_id: str, episode_id: str, job_id: str) -> None:
        if (job := self.translation_jobs.get((series_id, episode_id))) and job["jobId"] == job_id: job["status"] = "failed"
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
    def _translation_job_key(series_id: str, episode_id: str) -> dict[str, str]: return {"PK": f"SERIES#{series_id}", "SK": f"TRANSLATION#{episode_id}"}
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
        return normalize_series_index(self._payload(item), self.list_episodes(series_id))
    def add_series(self, series: dict[str, Any]) -> dict[str, Any]:
        return self.get_series(series["id"]) or (self._put(self._series_key(series["id"]), "series", series) or self.get_series(series["id"]))
    def delete_series(self, series_id: str) -> None:
        """Cascades across everything keyed under this series' own partition —
        metadata, episodes, translation jobs, the conversation pointer — plus
        the S3 blobs list_episodes/get_episode never clean up on their own.
        Per-user progress rows (PK: USER#*, a different partition entirely)
        are left behind on purpose: this is a single-reader-account app, so
        an orphaned pointer to a deleted series' last-read episode is dead
        weight nobody else can trip over, and chasing it down would mean a
        full table scan to remove one harmless row."""
        pk = f"SERIES#{series_id}"
        items = self.table.query(KeyConditionExpression="PK = :pk", ExpressionAttributeValues={":pk": pk}).get("Items", [])
        with self.table.batch_writer() as batch:
            for item in items:
                batch.delete_item(Key={"PK": item["PK"], "SK": item["SK"]})
        for prefix in (f"episodes/{series_id}/", f"conversations/{series_id}/"):
            self._delete_s3_prefix(prefix)
    def _delete_s3_prefix(self, prefix: str) -> None:
        token: str | None = None
        while True:
            kwargs: dict[str, Any] = {"Bucket": self.bucket, "Prefix": prefix}
            if token:
                kwargs["ContinuationToken"] = token
            page = self.s3.list_objects_v2(**kwargs)
            keys = [{"Key": obj["Key"]} for obj in page.get("Contents", [])]
            if keys:
                self.s3.delete_objects(Bucket=self.bucket, Delete={"Objects": keys})
            if not page.get("IsTruncated"):
                break
            token = page.get("NextContinuationToken")
    def update_series_metadata(self, series_id: str, metadata: dict[str, str]) -> None:
        series = self.get_series(series_id)
        if series is None: raise KeyError(series_id)
        series.update(metadata); series["status"] = "active"; self._put(self._series_key(series_id), "series", series)
    def update_series_publication(self, series_id: str, publication: dict[str, Any]) -> None:
        series = self.get_series(series_id)
        if series is None: raise KeyError(series_id)
        series["publication"] = publication
        self._put(self._series_key(series_id), "series", series)
    def record_sync(self, series_id: str, *, synced_at: str, kakuyomu_updated_at: str | None) -> None:
        # Read-modify-write, same shape as update_series_metadata above. This
        # runs once per series per scheduled sync (every 4 hours at most) —
        # a conditional-write dance here would be solving a race that doesn't
        # exist, unlike the translation-job methods below, which do.
        series = self.get_series(series_id)
        if series is None: raise KeyError(series_id)
        series["lastSyncedAt"] = synced_at
        if kakuyomu_updated_at:
            series["lastKakuyomuUpdateAt"] = kakuyomu_updated_at
        self._put(self._series_key(series_id), "series", series)
    def save_episode(self, episode: dict[str, Any]) -> None:
        raw = episode["rawText"]; metadata = {key: value for key, value in episode.items() if key != "rawText"}
        self.s3.put_object(Bucket=self.bucket, Key=self._blob_name(episode["seriesId"], episode["episodeId"], "raw"), Body=raw.encode("utf-8"), ContentType="text/markdown; charset=utf-8")
        self._put(self._episode_key(episode["seriesId"], episode["episodeId"]), "episode", metadata)
    def list_episodes(self, series_id: str) -> list[dict[str, Any]]:
        rows = self.table.query(KeyConditionExpression="PK = :pk AND begins_with(SK, :prefix)", ExpressionAttributeValues={":pk": f"SERIES#{series_id}", ":prefix": "EPISODE#"}).get("Items", [])
        return sort_numbered(self._payload(row) for row in rows)
    def get_episode(self, series_id: str, episode_id: str) -> dict[str, Any] | None:
        from botocore.exceptions import ClientError
        item = self.table.get_item(Key=self._episode_key(series_id, episode_id)).get("Item")
        if not item: return None
        data = self._payload(item)
        for kind, key in (("raw", "rawText"), ("translated", "translatedText"), ("translated-html", "translatedHtml")):
            try: data[key] = self.s3.get_object(Bucket=self.bucket, Key=self._blob_name(series_id, episode_id, kind))["Body"].read().decode("utf-8")
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") not in {"NoSuchKey", "404"} or kind == "raw":
                    raise
                data[key] = None
        return data
    def save_translation(self, series_id: str, episode_id: str, text: str, html: str | None = None) -> None:
        self.s3.put_object(Bucket=self.bucket, Key=self._blob_name(series_id, episode_id, "translated"), Body=text.encode("utf-8"), ContentType="text/markdown; charset=utf-8")
        if html is not None:
            self.s3.put_object(Bucket=self.bucket, Key=self._blob_name(series_id, episode_id, "translated-html"), Body=html.encode("utf-8"), ContentType="text/html; charset=utf-8")
    def reset_conversation(self, series_id: str) -> None:
        self.table.delete_item(Key=self._conversation_key(series_id))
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
    def get_translation_job(self, series_id: str, episode_id: str) -> dict[str, Any] | None:
        item = self.table.get_item(Key=self._translation_job_key(series_id, episode_id)).get("Item")
        return self._payload(item) if item else None
    def create_translation_job(self, series_id: str, episode_id: str, *, force: bool) -> tuple[dict[str, Any], bool]:
        import uuid
        from boto3.dynamodb.conditions import Attr
        job = {"jobId": uuid.uuid4().hex, "status": "queued", "force": force, "createdAt": datetime.now(UTC).isoformat()}
        try: self.table.put_item(Item={**self._translation_job_key(series_id, episode_id), "entityType": "translation_job", "jobId": job["jobId"], "status": "queued", "payload": json.dumps(job)}, ConditionExpression=Attr("PK").not_exists() | Attr("status").is_in(["failed", "completed"]))
        except self.table.meta.client.exceptions.ConditionalCheckFailedException: return self.get_translation_job(series_id, episode_id) or job, False
        return job, True
    def claim_translation_job(self, series_id: str, episode_id: str, job_id: str) -> bool:
        from boto3.dynamodb.conditions import Attr
        now = int(datetime.now(UTC).timestamp()); condition = Attr("jobId").eq(job_id) & (Attr("status").is_in(["queued", "failed"]) | (Attr("status").eq("running") & Attr("leaseExpiresAt").lt(now)))
        try: self.table.update_item(Key=self._translation_job_key(series_id, episode_id), UpdateExpression="SET #status = :status, leaseExpiresAt = :lease, payload = :payload", ConditionExpression=condition, ExpressionAttributeNames={"#status": "status"}, ExpressionAttributeValues={":status": "running", ":lease": now + 930, ":payload": json.dumps({"jobId": job_id, "status": "running"})})
        except self.table.meta.client.exceptions.ConditionalCheckFailedException: return False
        return True
    def complete_translation_job(self, series_id: str, episode_id: str, job_id: str) -> None: self._set_translation_job_status(series_id, episode_id, job_id, "completed")
    def fail_translation_job(self, series_id: str, episode_id: str, job_id: str) -> None: self._set_translation_job_status(series_id, episode_id, job_id, "failed")
    def _set_translation_job_status(self, series_id: str, episode_id: str, job_id: str, status: str) -> None:
        from boto3.dynamodb.conditions import Attr
        try: self.table.update_item(Key=self._translation_job_key(series_id, episode_id), UpdateExpression="SET #status = :status, payload = :payload", ConditionExpression=Attr("jobId").eq(job_id), ExpressionAttributeNames={"#status": "status"}, ExpressionAttributeValues={":status": status, ":payload": json.dumps({"jobId": job_id, "status": status})})
        except self.table.meta.client.exceptions.ConditionalCheckFailedException: return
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
