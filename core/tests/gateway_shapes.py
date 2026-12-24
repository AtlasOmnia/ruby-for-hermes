"""Send results in the shape of the installed Hermes' ``gateway.platforms._shared`` delivery contract (#43 tests)."""
SPLIT_OK = {"success": True, "message_id": "501", "delivered_message_ids": ["501", "502", "503"]}
PARTIAL_FAIL = {"error": "chunk 2 failed", "delivery": "partial", "delivered_message_ids": ["601"]}
