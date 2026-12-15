"""Клиент sheets-proxy: чтение и запись Google Sheets без OAuth в сервисе."""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request


class SheetsError(RuntimeError):
    pass


class SheetsClient:
    def __init__(self, base_url: str, api_key: str, timeout: int = 60):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    def _request(self, method: str, path: str, body: dict | None = None, params: dict | None = None):
        url = f"{self.base_url}{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(url, data=data, method=method)
        request.add_header("X-API-Key", self.api_key)
        if data:
            request.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode())
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:500]
            raise SheetsError(f"sheets-proxy {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise SheetsError(f"sheets-proxy недоступен: {exc.reason}") from exc

    def get_values(self, spreadsheet_id: str, sheet_name: str, cell_range: str = "A1:BF") -> list[list[str]]:
        quoted = urllib.parse.quote(f"'{sheet_name}'!{cell_range}", safe="")
        url = f"/v4/spreadsheets/{spreadsheet_id}/values/{quoted}"
        payload = self._request("GET", url, params={"majorDimension": "ROWS"})
        return payload.get("values", [])

    def get_modified_time(self, spreadsheet_id: str) -> str | None:
        """Drive API прокси не проксирует; оставлено на будущее расширение."""
        return None

    def ensure_sheet(self, spreadsheet_id: str, sheet_name: str) -> None:
        meta = self._request("GET", f"/v4/spreadsheets/{spreadsheet_id}", params={"fields": "sheets.properties"})
        titles = {s["properties"]["title"] for s in meta.get("sheets", [])}
        if sheet_name in titles:
            return
        self._request(
            "POST",
            f"/v4/spreadsheets/{spreadsheet_id}:batchUpdate",
            {"requests": [{"addSheet": {"properties": {"title": sheet_name}}}]},
        )

    def update_values(self, spreadsheet_id: str, sheet_name: str, values: list[list[str]], cell_range: str = "A1") -> None:
        quoted = urllib.parse.quote(f"'{sheet_name}'!{cell_range}", safe="!")
        self._request(
            "POST",
            f"/v4/spreadsheets/{spreadsheet_id}/values/{quoted}",
            {"values": values, "majorDimension": "ROWS"},
            params={"valueInputOption": "RAW"},
        )
