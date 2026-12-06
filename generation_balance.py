"""Provider adapters must call pause on confirmed insufficient credit only."""
from contextlib import closing

class BalanceGuard:
    def __init__(self, queue, provider):
        self.queue, self.provider = queue, provider
        with closing(queue.connect()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS generation_balance (provider TEXT PRIMARY KEY, paused INTEGER NOT NULL, notified INTEGER NOT NULL)")
    def allowed(self):
        with closing(self.queue.connect()) as db:
            row = db.execute("SELECT paused FROM generation_balance WHERE provider=?", (self.provider,)).fetchone()
            return not row or not row[0]
    def pause(self, telegram):
        with closing(self.queue.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR IGNORE INTO generation_balance VALUES (?,1,0)", (self.provider,))
            db.execute("UPDATE generation_balance SET paused=1 WHERE provider=?", (self.provider,))
            notified = db.execute("SELECT notified FROM generation_balance WHERE provider=?", (self.provider,)).fetchone()[0]
            if notified:
                return
            admin = str(telegram.admin_chat_id).strip()
            if not admin.isdecimal() or admin == str(telegram.channel_id).strip():
                raise ValueError("Private founder chat required")
        telegram.send_message(admin, "⚠️ Недостаточно средств на балансе генератора " + self.provider + ". Генерация приостановлена. Задания сохранены. Пополните баланс.")
        with closing(self.queue.connect()) as db, db:
            db.execute("UPDATE generation_balance SET notified=1 WHERE provider=?", (self.provider,))
    def resume_after_verified_credit(self):
        """Call only after provider confirms sufficient credit."""
        with closing(self.queue.connect()) as db, db:
            db.execute("DELETE FROM generation_balance WHERE provider=?", (self.provider,))
