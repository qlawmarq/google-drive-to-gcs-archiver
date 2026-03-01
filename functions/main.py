"""Cloud Function: Google Drive → GCS folder sync.

Syncs a Google Drive folder tree to a GCS bucket, preserving the directory
structure.  Uses the Drive Changes API for efficient incremental syncs after
the initial full scan.

Entry point: drive_sync (HTTP, invoked by Cloud Scheduler)
"""

import io
import json
import logging
import os
import time
from datetime import UTC, datetime

import functions_framework
import google.auth
from google.cloud import storage
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
BUCKET_NAME = os.environ.get("BUCKET_NAME", "")
DRIVE_FOLDER_ID = os.environ.get("DRIVE_FOLDER_ID", "")
STATE_OBJECT = "state/sync_state.json"
MAX_FILES_PER_RUN = int(os.environ.get("MAX_FILES_PER_RUN", "500"))
TIMEOUT_SECONDS = int(os.environ.get("TIMEOUT_SECONDS", "480"))
LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO").upper()

logging.getLogger().setLevel(getattr(logging, LOG_LEVEL, logging.INFO))

# Google-native mimeTypes that cannot be downloaded directly
GOOGLE_NATIVE_MIMETYPES = {
    "application/vnd.google-apps.document",
    "application/vnd.google-apps.spreadsheet",
    "application/vnd.google-apps.presentation",
    "application/vnd.google-apps.form",
    "application/vnd.google-apps.drawing",
    "application/vnd.google-apps.site",
    "application/vnd.google-apps.jam",
    "application/vnd.google-apps.map",
    "application/vnd.google-apps.shortcut",
    "application/vnd.google-apps.folder",
}

# Fields requested from the Drive API for file metadata
_FILE_FIELDS = "id, name, mimeType, modifiedTime, parents"
_LIST_FIELDS = f"nextPageToken, files({_FILE_FIELDS})"

# ---------------------------------------------------------------------------
# Timer for timeout management
# ---------------------------------------------------------------------------
_start_time: float = 0.0


def _should_stop() -> bool:
    """Return True when we are close to the Cloud Function timeout."""
    return (time.time() - _start_time) > (TIMEOUT_SECONDS - 60)


# ---------------------------------------------------------------------------
# Drive API helpers
# ---------------------------------------------------------------------------
def _get_drive_service():
    creds, _ = google.auth.default(
        scopes=["https://www.googleapis.com/auth/drive.readonly"]
    )
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def _list_folder_children(drive_service, folder_id: str) -> list[dict]:
    """List all direct children of a Drive folder (handles pagination)."""
    items: list[dict] = []
    q = f"'{folder_id}' in parents and trashed = false"
    page_token = None
    while True:
        resp = (
            drive_service.files()
            .list(
                q=q,
                spaces="drive",
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
                fields=_LIST_FIELDS,
                pageToken=page_token,
                pageSize=1000,
            )
            .execute()
        )
        items.extend(resp.get("files", []))
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    return items


# ---------------------------------------------------------------------------
# State management  (stored in GCS as JSON)
# ---------------------------------------------------------------------------
def _new_state() -> dict:
    return {
        "changes_token": None,
        "sync_mode": "initial",
        "initial_scan_queue": [],
        "folder_cache": {},
        "last_run": None,
        "stats": {"total_synced": 0, "total_skipped": 0},
    }


def _load_state(storage_client: storage.Client, bucket_name: str) -> dict:
    bucket = storage_client.bucket(bucket_name)
    blob = bucket.blob(STATE_OBJECT)
    if blob.exists():
        try:
            return json.loads(blob.download_as_text())
        except Exception:
            logging.warning("Failed to parse state; starting fresh")
    return _new_state()


def _save_state(storage_client: storage.Client, bucket_name: str, state: dict) -> None:
    state["last_run"] = datetime.now(UTC).isoformat()
    bucket = storage_client.bucket(bucket_name)
    blob = bucket.blob(STATE_OBJECT)
    blob.upload_from_string(
        json.dumps(state, ensure_ascii=False, indent=2),
        content_type="application/json",
    )


# ---------------------------------------------------------------------------
# Path resolution
# ---------------------------------------------------------------------------
def _resolve_path(
    drive_service,
    file_info: dict,
    root_folder_id: str,
    folder_cache: dict,
) -> str | None:
    """Build the GCS object path for a Drive file.

    Walks up the parent chain using *folder_cache*.  Returns None if the file
    is not under *root_folder_id*.
    """
    parts: list[str] = [file_info["name"]]
    current_parent = (file_info.get("parents") or [None])[0]
    if current_parent is None:
        return None

    visited: set[str] = set()
    while current_parent and current_parent != root_folder_id:
        if current_parent in visited:
            logging.warning(
                "Cycle detected in folder hierarchy for %s", file_info["id"]
            )
            return None
        visited.add(current_parent)

        if current_parent in folder_cache:
            entry = folder_cache[current_parent]
            parts.append(entry["name"])
            current_parent = entry.get("parent_id")
        else:
            # Fetch folder metadata from Drive API
            try:
                folder_meta = (
                    drive_service.files()
                    .get(
                        fileId=current_parent,
                        fields="id, name, parents",
                        supportsAllDrives=True,
                    )
                    .execute()
                )
                parent_id = (folder_meta.get("parents") or [None])[0]
                folder_cache[current_parent] = {
                    "name": folder_meta["name"],
                    "parent_id": parent_id,
                }
                parts.append(folder_meta["name"])
                current_parent = parent_id
            except Exception:
                logging.warning(
                    "Cannot resolve parent %s for file %s",
                    current_parent,
                    file_info["id"],
                )
                return None

    if current_parent != root_folder_id:
        return None  # not under the target folder tree

    parts.reverse()
    return "/".join(parts)


# ---------------------------------------------------------------------------
# File sync
# ---------------------------------------------------------------------------
def _sync_file(
    drive_service,
    storage_client: storage.Client,
    file_info: dict,
    gcs_path: str,
) -> bool:
    """Download one file from Drive and upload to GCS. Returns True if synced."""
    bucket = storage_client.bucket(BUCKET_NAME)
    blob = bucket.blob(gcs_path)

    # Skip if GCS already has the same or newer version
    if blob.exists():
        blob.reload()
        meta = blob.metadata or {}
        existing_modified = meta.get("drive_modified_time", "")
        if existing_modified and existing_modified >= file_info["modifiedTime"]:
            logging.debug("Skipping (up-to-date): %s", gcs_path)
            return False

    # Download from Drive
    buf = io.BytesIO()
    request = drive_service.files().get_media(fileId=file_info["id"])
    downloader = MediaIoBaseDownload(buf, request)
    done = False
    while not done:
        status, done = downloader.next_chunk()
    buf.seek(0)

    # Upload to GCS with metadata
    blob.metadata = {
        "drive_file_id": file_info["id"],
        "drive_modified_time": file_info["modifiedTime"],
        "drive_parent_id": (file_info.get("parents") or [""])[0],
        "sync_source": "google-drive",
        "synced_at": datetime.now(UTC).isoformat(),
    }
    blob.upload_from_file(
        buf,
        content_type=file_info.get("mimeType", "application/octet-stream"),
    )
    blob.patch()
    logging.info("Synced: %s", gcs_path)
    return True


# ---------------------------------------------------------------------------
# Full scan (initial sync via BFS)
# ---------------------------------------------------------------------------
def _full_sync(
    drive_service,
    storage_client: storage.Client,
    state: dict,
) -> dict:
    """BFS over the Drive folder tree.  Saves progress so the next invocation
    can resume where we left off."""
    stats = {"synced": 0, "skipped": 0}
    folder_cache: dict = state.get("folder_cache", {})
    queue: list[str] = state.get("initial_scan_queue", [])

    # First invocation: seed the queue with the root folder and get the
    # changes start-page-token *before* we begin scanning so that any
    # modifications that happen while we scan will be picked up by
    # incremental sync later.
    if not queue and state.get("sync_mode") == "initial":
        queue.append(DRIVE_FOLDER_ID)
        try:
            token_resp = (
                drive_service.changes()
                .getStartPageToken(supportsAllDrives=True)
                .execute()
            )
            state["changes_token"] = token_resp.get("startPageToken")
            logging.info("Obtained changes start token: %s", state["changes_token"])
        except Exception as exc:
            logging.warning("Failed to get changes start token: %s", exc)

    files_processed = 0

    while queue:
        if _should_stop() or files_processed >= MAX_FILES_PER_RUN:
            logging.info(
                "Pausing full sync (processed=%d, queue=%d)",
                files_processed,
                len(queue),
            )
            break

        folder_id = queue.pop(0)
        children = _list_folder_children(drive_service, folder_id)

        for child in children:
            if _should_stop() or files_processed >= MAX_FILES_PER_RUN:
                break

            mime = child.get("mimeType", "")

            # Sub-folder: add to queue and cache
            if mime == "application/vnd.google-apps.folder":
                parent_id = (child.get("parents") or [None])[0]
                folder_cache[child["id"]] = {
                    "name": child["name"],
                    "parent_id": parent_id,
                }
                queue.append(child["id"])
                continue

            # Skip Google-native files
            if mime in GOOGLE_NATIVE_MIMETYPES:
                logging.debug("Skipping Google native: %s (%s)", child["name"], mime)
                stats["skipped"] += 1
                continue

            # Resolve GCS path
            gcs_path = _resolve_path(
                drive_service, child, DRIVE_FOLDER_ID, folder_cache
            )
            if gcs_path is None:
                stats["skipped"] += 1
                continue

            try:
                if _sync_file(drive_service, storage_client, child, gcs_path):
                    stats["synced"] += 1
                else:
                    stats["skipped"] += 1
            except Exception as exc:
                logging.error("Failed to sync %s: %s", child["name"], exc)
                stats["skipped"] += 1

            files_processed += 1

    # Persist progress
    state["initial_scan_queue"] = queue
    state["folder_cache"] = folder_cache
    state["stats"]["total_synced"] += stats["synced"]
    state["stats"]["total_skipped"] += stats["skipped"]

    if not queue:
        state["sync_mode"] = "incremental"
        logging.info("Initial full sync complete")

    _save_state(storage_client, BUCKET_NAME, state)
    return stats


# ---------------------------------------------------------------------------
# Incremental sync (via Changes API)
# ---------------------------------------------------------------------------
def _incremental_sync(
    drive_service,
    storage_client: storage.Client,
    state: dict,
) -> dict:
    stats = {"synced": 0, "skipped": 0}
    folder_cache: dict = state.get("folder_cache", {})
    page_token = state.get("changes_token")
    files_processed = 0

    if not page_token:
        # Token missing/expired → fall back to full rescan
        logging.warning("No changes token; falling back to full sync")
        state["sync_mode"] = "initial"
        state["initial_scan_queue"] = []
        _save_state(storage_client, BUCKET_NAME, state)
        return _full_sync(drive_service, storage_client, state)

    try:
        while page_token:
            if _should_stop() or files_processed >= MAX_FILES_PER_RUN:
                break

            resp = (
                drive_service.changes()
                .list(
                    pageToken=page_token,
                    spaces="drive",
                    supportsAllDrives=True,
                    includeItemsFromAllDrives=True,
                    fields=f"nextPageToken, newStartPageToken, changes(fileId, removed, file({_FILE_FIELDS}))",
                    pageSize=1000,
                )
                .execute()
            )

            for change in resp.get("changes", []):
                if _should_stop() or files_processed >= MAX_FILES_PER_RUN:
                    break

                # Removed / trashed → skip (archive-only, no deletes)
                if change.get("removed"):
                    continue

                file_info = change.get("file")
                if not file_info:
                    continue

                mime = file_info.get("mimeType", "")

                # Folder change → update cache
                if mime == "application/vnd.google-apps.folder":
                    parent_id = (file_info.get("parents") or [None])[0]
                    folder_cache[file_info["id"]] = {
                        "name": file_info["name"],
                        "parent_id": parent_id,
                    }
                    continue

                # Skip Google-native files
                if mime in GOOGLE_NATIVE_MIMETYPES:
                    logging.debug(
                        "Skipping Google native: %s (%s)", file_info["name"], mime
                    )
                    stats["skipped"] += 1
                    continue

                # Check if file is under our root folder
                gcs_path = _resolve_path(
                    drive_service, file_info, DRIVE_FOLDER_ID, folder_cache
                )
                if gcs_path is None:
                    stats["skipped"] += 1
                    continue

                try:
                    if _sync_file(drive_service, storage_client, file_info, gcs_path):
                        stats["synced"] += 1
                    else:
                        stats["skipped"] += 1
                except Exception as exc:
                    logging.error("Failed to sync %s: %s", file_info["name"], exc)
                    stats["skipped"] += 1

                files_processed += 1

            # Advance page token
            page_token = resp.get("nextPageToken")
            if not page_token:
                new_token = resp.get("newStartPageToken")
                if new_token:
                    state["changes_token"] = new_token

    except Exception as exc:
        err_str = str(exc)
        if "startPageToken" in err_str or "invalid" in err_str.lower():
            logging.warning("Changes token expired; scheduling full rescan: %s", exc)
            state["sync_mode"] = "initial"
            state["initial_scan_queue"] = []
            state["changes_token"] = None
        else:
            raise
    finally:
        state["folder_cache"] = folder_cache
        state["stats"]["total_synced"] += stats["synced"]
        state["stats"]["total_skipped"] += stats["skipped"]
        _save_state(storage_client, BUCKET_NAME, state)

    return stats


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
@functions_framework.http
def drive_sync(request):
    """HTTP Cloud Function invoked by Cloud Scheduler."""
    global _start_time
    _start_time = time.time()

    if not BUCKET_NAME or not DRIVE_FOLDER_ID:
        logging.error("BUCKET_NAME or DRIVE_FOLDER_ID is not set")
        return ("Missing configuration", 500)

    storage_client = storage.Client()
    drive_service = _get_drive_service()
    state = _load_state(storage_client, BUCKET_NAME)

    if state.get("sync_mode") == "incremental" and state.get("changes_token"):
        result = _incremental_sync(drive_service, storage_client, state)
    else:
        result = _full_sync(drive_service, storage_client, state)

    msg = f"Drive sync completed. synced={result['synced']} skipped={result['skipped']}"
    logging.info(msg)
    return {"message": msg, **result}
