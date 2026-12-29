import hashlib
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import requests

from .config import Settings
from .diagnostics import Diagnostics


class CachedClient:
    def __init__(self, settings: Settings, diagnostics: Diagnostics) -> None:
        self.settings = settings
        self.diagnostics = diagnostics
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "eixample-map/0.2 local-map-generator"})
        self.metadata: dict[str, dict[str, Any]] = {}
        if settings.metadata_path.is_file():
            try:
                stored = json.loads(settings.metadata_path.read_text(encoding="utf-8"))
                self.metadata = {str(item["url"]): item for item in stored}
            except (json.JSONDecodeError, KeyError, TypeError) as error:
                diagnostics.add("invalid_source_metadata", str(error), severity="warning")

    def get(self, url: str, cache_path: Path, source: str, license_name: str) -> bytes | None:
        cache_hit = cache_path.is_file()
        content: bytes | None
        if cache_hit:
            content = cache_path.read_bytes()
            downloaded_at = datetime.fromtimestamp(cache_path.stat().st_mtime, UTC).isoformat()
            self.diagnostics.set_metric(f"cache_hit:{source}", "yes")
        else:
            content = self._download(url, cache_path, source)
            if content is None:
                return None
            downloaded_at = datetime.now(UTC).isoformat()

        if content is None:
            return None
        self.metadata[url] = {
            "url": url,
            "source": source,
            "license": license_name,
            "sha256": hashlib.sha256(content).hexdigest(),
            "downloaded_at": downloaded_at,
            "cache_path": str(cache_path.relative_to(self.settings.root)),
            "cache_hit": cache_hit,
        }
        return content

    def get_json(
        self,
        url: str,
        cache_path: Path,
        source: str,
        license_name: str = "CC BY 4.0",
    ) -> Any | None:
        content = self.get(url, cache_path, source, license_name)
        if content is None:
            return None
        try:
            return json.loads(content)
        except json.JSONDecodeError as error:
            self.diagnostics.add("invalid_json", f"{url}: {error}", severity="error")
            return None

    def write_metadata(self) -> None:
        self.settings.metadata_path.parent.mkdir(parents=True, exist_ok=True)
        payload = list(self.metadata.values())
        self.settings.metadata_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def _download(self, url: str, cache_path: Path, source: str) -> bytes | None:
        for attempt in range(1, self.settings.request_retries + 1):
            try:
                response = self.session.get(url, timeout=self.settings.request_timeout_seconds)
                response.raise_for_status()
                content = response.content
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                temporary = cache_path.with_suffix(cache_path.suffix + ".tmp")
                temporary.write_bytes(content)
                temporary.replace(cache_path)
                time.sleep(self.settings.request_delay_seconds)
                return content
            except requests.RequestException as error:
                self.diagnostics.add(
                    "http_error",
                    f"{source} {url} (intent {attempt}): {error}",
                    severity="warning",
                )
                time.sleep(self.settings.request_delay_seconds * attempt)
        self.diagnostics.add("http_failed", f"No s’ha pogut descarregar {url}", severity="error")
        return None
