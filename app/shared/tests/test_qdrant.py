"""Tests for shared.qdrant — point_id, search signatures, and utility methods."""

from shared.qdrant import QdrantEmailClient


class TestPointId:
    def test_deterministic(self):
        """Same message_id always produces the same point_id (ADR-008)."""
        mid = "<abc@example.com>"
        assert QdrantEmailClient.point_id(mid) == QdrantEmailClient.point_id(mid)

    def test_different_ids(self):
        """Different message_ids produce different point_ids."""
        id1 = QdrantEmailClient.point_id("<a@ex.com>")
        id2 = QdrantEmailClient.point_id("<b@ex.com>")
        assert id1 != id2

    def test_returns_string(self):
        """point_id returns a string UUID."""
        result = QdrantEmailClient.point_id("<test@ex.com>")
        assert isinstance(result, str)
        assert len(result) == 36  # UUID format: 8-4-4-4-12


class TestSearchSignatures:
    """Verify search/get_recent/metadata_search accept the new parameters."""

    def test_search_accepts_recipient(self):
        """search() accepts a recipient parameter."""
        import inspect

        sig = inspect.signature(QdrantEmailClient.search)
        assert "recipient" in sig.parameters

    def test_get_recent_accepts_recipient(self):
        """get_recent() accepts a recipient parameter."""
        import inspect

        sig = inspect.signature(QdrantEmailClient.get_recent)
        assert "recipient" in sig.parameters

    def test_metadata_search_exists(self):
        """metadata_search() method exists with expected parameters."""
        import inspect

        assert hasattr(QdrantEmailClient, "metadata_search")
        sig = inspect.signature(QdrantEmailClient.metadata_search)
        params = list(sig.parameters.keys())
        assert "text" in params
        assert "accounts" in params
        assert "sender" in params
        assert "recipient" in params
        assert "limit" in params
