"""Explicit configuration loading, never at import time."""

import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    database_url: str = field(repr=False)
    object_root: Path
    secure_cookies: bool = False
    ocr_engine: str = "windows"
    ocr_python: Path | None = field(default=None, repr=False)
    archive_root: Path | None = field(default=None, repr=False)
    statement_ai_key_file: Path | None = field(default=None, repr=False)
    statement_ai_evidence_root: Path | None = field(default=None, repr=False)
    statement_ai_model: str = "deepseek-flash"
    chat_require_single_source_confirmation: bool = False

    def __post_init__(self):
        if not isinstance(self.chat_require_single_source_confirmation, bool):
            raise ValueError("CHAT_SINGLE_SOURCE_CONFIGURATION_INVALID")
        if (
            any(
                path is not None and (not isinstance(path, Path) or not path.is_absolute())
                for path in (self.statement_ai_key_file, self.statement_ai_evidence_root)
            )
            or (self.statement_ai_key_file is None) != (self.statement_ai_evidence_root is None)
            or self.statement_ai_model != "deepseek-flash"
        ):
            raise ValueError("STATEMENT_AI_CONFIGURATION_INVALID")
        if self.archive_root is not None and (
            not isinstance(self.archive_root, Path) or not self.archive_root.is_absolute()
        ):
            raise ValueError("ARCHIVE_CONFIGURATION_INVALID")
        if not isinstance(self.ocr_engine, str) or self.ocr_engine not in {"windows", "rapid"}:
            raise ValueError("OCR_ENGINE_UNSUPPORTED")
        if self.ocr_engine == "windows" and self.ocr_python is not None:
            raise ValueError("OCR_CONFIGURATION_INVALID")
        if self.ocr_engine == "rapid" and (
            not isinstance(self.ocr_python, Path)
            or not self.ocr_python.is_absolute()
            or not self.ocr_python.is_file()
        ):
            raise ValueError("OCR_INTERPRETER_UNAVAILABLE")

    @classmethod
    def load(cls, path: Path):
        value = json.loads(path.read_text(encoding="utf-8"))
        for field_name in ("statement_ai_key_file", "statement_ai_evidence_root"):
            if field_name in value and not isinstance(value[field_name], str):
                raise ValueError("STATEMENT_AI_CONFIGURATION_INVALID")
        if "archive_root" in value and not isinstance(value["archive_root"], str):
            raise ValueError("ARCHIVE_CONFIGURATION_INVALID")
        if "ocr_python" in value and not isinstance(value["ocr_python"], str):
            raise ValueError("OCR_CONFIGURATION_INVALID")
        if not isinstance(value.get("ocr_engine", "windows"), str):
            raise ValueError("OCR_ENGINE_UNSUPPORTED")
        return cls(
            value["database_url"],
            Path(value["object_root"]),
            value.get("secure_cookies", False),
            value.get("ocr_engine", "windows"),
            Path(value["ocr_python"]) if isinstance(value.get("ocr_python"), str) else None,
            Path(value["archive_root"]) if isinstance(value.get("archive_root"), str) else None,
            Path(value["statement_ai_key_file"]) if "statement_ai_key_file" in value else None,
            Path(value["statement_ai_evidence_root"])
            if "statement_ai_evidence_root" in value
            else None,
            value.get("statement_ai_model", "deepseek-flash"),
            value.get("chat_require_single_source_confirmation", False),
        )
