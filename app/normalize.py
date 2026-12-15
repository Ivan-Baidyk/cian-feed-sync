"""Нормализация значений из Google Sheets в типы Postgres.

Все функции терпимы к «человеческому» формату: неразрывные пробелы, символ рубля,
десятичная запятая, хвостовые пробелы, разные регистры.
"""
from __future__ import annotations

import re

NBSP = "\u00a0"
_MONEY_STRIP = re.compile(r"[₽$€]|руб\.?|р\.", re.IGNORECASE)
_DIGITS = re.compile(r"[^0-9,.\-]")

_TRUE = {"да", "yes", "true", "1", "есть", "+"}
_FALSE = {"нет", "no", "false", "0", "отсутствует", "-"}


def clean_text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).replace(NBSP, " ").replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.split("\n")]
    text = "\n".join(lines).strip()
    return text or None


def _to_number(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).replace(NBSP, "").replace(" ", "")
    text = _MONEY_STRIP.sub("", text)
    text = _DIGITS.sub("", text)
    if text in ("", "-", ".", ","):
        return None
    text = text.replace(",", ".")
    # 1.234.567 -> 1234567 (разделители тысяч точками)
    if text.count(".") > 1:
        text = text.replace(".", "")
    try:
        return float(text)
    except ValueError:
        return None


def parse_money(value: object) -> float | None:
    return _to_number(value)


def parse_decimal(value: object) -> float | None:
    return _to_number(value)


def parse_int(value: object) -> int | None:
    number = _to_number(value)
    if number is None:
        return None
    return int(round(number))


def parse_flag(value: object) -> bool | None:
    text = clean_text(value)
    if text is None:
        return None
    text = text.lower()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    return None


def parse_percent(value: object) -> float | None:
    return _to_number(value)


def mapped(value: object, mapping: dict[str, str] | None) -> str | None:
    """Перевод значения листа в код по справочнику (без учёта регистра и пробелов)."""
    text = clean_text(value)
    if text is None:
        return None
    if not mapping:
        return text
    normalized = {k.strip().lower(): v for k, v in mapping.items()}
    return normalized.get(text.lower(), text)


def split_multi(value: object) -> list[str]:
    """«a,Описание;b,Описание» -> ['a','b'] (для особенностей квартиры)."""
    text = clean_text(value)
    if not text:
        return []
    codes: list[str] = []
    for chunk in text.split(";"):
        code = chunk.split(",")[0].strip()
        if code:
            codes.append(code)
    return codes
