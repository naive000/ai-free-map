"""AI 動態管線的來源。每個模組提供 collect(ctx) -> [result, ...]。

result = {"name": 來源名, "items": [候選訊號], "last_item_at": "YYYY-MM-DD"|None,
          "stale": bool, "error": str|None, "state": (檔名, 物件)|None}
"""
