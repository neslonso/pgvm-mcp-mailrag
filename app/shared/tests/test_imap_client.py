"""Tests for shared.imap_client — parsing utilities and clean_body."""

import pytest

from shared.imap_client import (
    _parse_message_id_list,
    _safe_text,
    _strip_html,
    clean_body,
)


class TestParseMessageIdList:
    def test_single_id(self):
        assert _parse_message_id_list("<abc@ex.com>") == ["<abc@ex.com>"]

    def test_multiple_ids(self):
        raw = "<root@ex.com> <mid@ex.com> <last@ex.com>"
        assert _parse_message_id_list(raw) == [
            "<root@ex.com>",
            "<mid@ex.com>",
            "<last@ex.com>",
        ]

    def test_multiline_references(self):
        raw = "<root@ex.com>\n\t<mid@ex.com>"
        assert _parse_message_id_list(raw) == ["<root@ex.com>", "<mid@ex.com>"]

    def test_empty_string(self):
        assert _parse_message_id_list("") == []


class TestSafeText:
    def test_str_passthrough(self):
        assert _safe_text("hello") == "hello"

    def test_bytes_utf8(self):
        assert _safe_text(b"caf\xc3\xa9") == "caf\u00e9"

    def test_bytes_latin1(self):
        assert _safe_text(b"caf\xe9") == "caf\u00e9"


class TestStripHtml:
    def test_basic_tags(self):
        assert _strip_html("<p>Hello</p>") == "Hello"

    def test_br_to_newline(self):
        assert _strip_html("line1<br>line2") == "line1\nline2"

    def test_entities(self):
        assert _strip_html("A &amp; B &lt; C") == "A & B < C"


class TestCleanBody:
    def test_strips_quoted_lines(self):
        text = "My reply.\n> Original message\n> More original"
        assert clean_body(text) == "My reply."

    def test_stops_at_signature(self):
        text = "Body text here.\n-- \nJohn Doe\nCEO"
        assert clean_body(text) == "Body text here."

    def test_stops_at_underscores(self):
        text = "Body.\n___\nDisclaimer text"
        assert clean_body(text) == "Body."

    def test_stops_at_sent_from(self):
        text = "Body.\nSent from my iPhone"
        assert clean_body(text) == "Body."

    def test_stops_at_enviado_desde(self):
        text = "Body.\nEnviado desde mi dispositivo"
        assert clean_body(text) == "Body."

    def test_normalizes_blank_lines(self):
        text = "Para 1.\n\n\n\n\nPara 2."
        assert clean_body(text) == "Para 1.\n\nPara 2."

    def test_preserves_normal_text(self):
        text = "First paragraph.\n\nSecond paragraph."
        assert clean_body(text) == "First paragraph.\n\nSecond paragraph."
