-- 候補名單（Cloudflare D1，binding 名稱 DB）。可重複執行。
-- 建立（正式）：npx wrangler d1 execute <資料庫名> --remote --file schema/waitlist.sql
-- 建立（本機測試）：npx wrangler d1 execute <資料庫名> --local --file schema/waitlist.sql
-- email 一律存小寫；interest 是逗號分隔的類別（subsidy,contest,cloud,training,other 的子集，可為空字串）；created_at 是 UTC ISO 時間。
-- 刪除某人（對方要求刪除時）：DELETE FROM waitlist WHERE email = '<小寫 email>';
CREATE TABLE IF NOT EXISTS waitlist (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT NOT NULL UNIQUE,
  interest TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  source TEXT NOT NULL DEFAULT ''
);
