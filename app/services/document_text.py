"""Text rules shared by resume input and Word's XML writer."""

import re

# XML 1.0 allows tab, line feed and carriage return. Reject the remaining
# C0/C1 controls as well as surrogate code points and invalid XML characters.
UNSAFE_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff\ufffe\uffff]")
UNSAFE_TEXT_ERROR = "unsafe_document_text"
UNSAFE_TEXT_MESSAGE = "含有不可用的控制字符，请删除或重新输入。"


def contains_unsafe_text(value: object) -> bool:
    if isinstance(value, str):
        return UNSAFE_TEXT.search(value) is not None
    if isinstance(value, dict):
        return any(contains_unsafe_text(item) for item in value.values())
    if isinstance(value, list):
        return any(contains_unsafe_text(item) for item in value)
    return False


def clean_document_text(text: str) -> str:
    return UNSAFE_TEXT.sub("", text)


def clean_document_value(value: object):
    if isinstance(value, str):
        return clean_document_text(value)
    if isinstance(value, dict):
        return {key: clean_document_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [clean_document_value(item) for item in value]
    return value
