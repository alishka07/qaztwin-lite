"""Integration points for Claude. Not connected yet: implement the three functions below.

The rest of the portal already calls them:
  POST /api/enterprises/{id}/documents  -> extract_document()  (UI tab «Данные»)
  POST /api/enterprises/{id}/advisor    -> advise()            (UI tab «Анализ»)
  GET  /api/ai/status                   -> is_configured()

Until is_configured() returns True, those endpoints answer HTTP 501 and the UI shows
«LLM не подключён»; everything deterministic keeps working.

Contract:
  extract_document(data, filename, mime) -> DocumentExtraction (app/ai/schemas.py)
      data is the raw file (PDF or image). Send it as a document/image content block and ask
      for the DocumentExtraction JSON schema (structured outputs).
  advise(context) -> AdvisorResponse (app/ai/schemas.py)
      context comes from app/ai/context.py: deterministic findings with ₸ amounts and formulas,
      metrics vs benchmarks, anomalies, passport data. The advisor must not invent numbers:
      every Recommendation refers to a finding_id and the UI shows ₸ from that finding.
"""
from __future__ import annotations

from .schemas import AdvisorResponse, DocumentExtraction


class LLMNotConfigured(RuntimeError):
    pass


NOT_CONFIGURED_MSG = ("LLM не подключён: реализуйте функции в app/ai/llm.py "
                      "(extract_document, advise) и is_configured().")


def is_configured() -> bool:
    return False


def model_name() -> str | None:
    return None


def extract_document(data: bytes, filename: str, mime: str) -> DocumentExtraction:
    raise LLMNotConfigured(NOT_CONFIGURED_MSG)


def advise(context: dict) -> AdvisorResponse:
    raise LLMNotConfigured(NOT_CONFIGURED_MSG)
