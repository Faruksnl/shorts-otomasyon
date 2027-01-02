"""Telegram botu ile telefondan onay alma."""
import time

import requests

from .common import env, log


class Bot:
    def __init__(self):
        self.token = env("TELEGRAM_BOT_TOKEN")
        self.chat_id = str(env("TELEGRAM_CHAT_ID"))
        self.api = f"https://api.telegram.org/bot{self.token}"
        self.offset = None
        self._skip_old_updates()

    def _req(self, method: str, http_timeout: int = 60, files=None, **params):
        for attempt in range(5):
            try:
                if files:
                    # tekrar denemede dosya baştan okunmalı (yoksa boş dosya gider)
                    for fh in files.values():
                        if hasattr(fh, "seek"):
                            fh.seek(0)
                    r = requests.post(f"{self.api}/{method}", data=params,
                                      files=files, timeout=http_timeout)
                else:
                    r = requests.post(f"{self.api}/{method}", json=params,
                                      timeout=http_timeout)
                data = r.json()
                if data.get("ok"):
                    return data["result"]
                log(f"Telegram {method} hatası:", data.get("description"))
                if r.status_code == 429:
                    time.sleep(data.get("parameters", {}).get("retry_after", 5))
                    continue
                raise RuntimeError(data.get("description"))
            except requests.RequestException as e:
                log("Telegram bağlantı hatası, tekrar deneniyor:", e)
                time.sleep(5 * (attempt + 1))
        raise RuntimeError(f"Telegram {method} başarısız")

    def _skip_old_updates(self):
        """Eski buton tıklamalarını yok say, sadece bundan sonrakileri dinle."""
        self._req("deleteWebhook")
        ups = self._req("getUpdates", http_timeout=30, offset=-1, timeout=0)
        self.offset = ups[-1]["update_id"] + 1 if ups else None

    def send(self, text: str, buttons=None):
        params = {"chat_id": self.chat_id, "text": text, "parse_mode": "HTML",
                  "disable_web_page_preview": True}
        if buttons:
            params["reply_markup"] = {"inline_keyboard": buttons}
        return self._req("sendMessage", **params)

    def send_video(self, path, caption: str, buttons=None, width=1080, height=1920,
                   duration=None):
        import json
        # width/height verilmezse Telegram dikey videoyu yanlış oranla gösterebiliyor
        params = {"chat_id": self.chat_id, "caption": caption[:1000],
                  "parse_mode": "HTML", "supports_streaming": "true",
                  "width": str(width), "height": str(height)}
        if duration:
            params["duration"] = str(int(round(duration)))
        if buttons:
            params["reply_markup"] = json.dumps({"inline_keyboard": buttons})
        with open(path, "rb") as f:
            return self._req("sendVideo", http_timeout=300, files={"video": f}, **params)

    def wait_choice(self, message_id: int, valid: set, minutes: int):
        """Belirtilen mesajdaki butonlardan birine basılmasını bekler.
        Süre dolarsa None döner."""
        deadline = time.time() + minutes * 60
        while time.time() < deadline:
            params = {"timeout": 50, "allowed_updates": ["callback_query"]}
            if self.offset is not None:
                params["offset"] = self.offset
            try:
                ups = self._req("getUpdates", http_timeout=70, **params)
            except RuntimeError:
                time.sleep(10)
                continue
            for u in ups:
                self.offset = u["update_id"] + 1
                cq = u.get("callback_query")
                if not cq:
                    continue
                if str(cq["message"]["chat"]["id"]) != self.chat_id:
                    continue  # başkası basmış, yok say
                if cq["message"]["message_id"] != message_id or cq.get("data") not in valid:
                    self._answer(cq["id"], "Bu buton artık geçerli değil.")
                    continue
                self._answer(cq["id"], "Alındı ✅")
                self._remove_buttons(message_id)
                return cq["data"]
        self._remove_buttons(message_id)
        return None

    def wait_choice_or_video(self, message_id: int, valid: set, minutes: int, dest):
        """Buton ya da kullanıcının gönderdiği video klibini bekler.
        ('choice', data) / ('video', Path) / (None, None) döner."""
        deadline = time.time() + minutes * 60
        while time.time() < deadline:
            params = {"timeout": 50, "allowed_updates": ["callback_query", "message"]}
            if self.offset is not None:
                params["offset"] = self.offset
            try:
                ups = self._req("getUpdates", http_timeout=70, **params)
            except RuntimeError:
                time.sleep(10)
                continue
            for u in ups:
                self.offset = u["update_id"] + 1
                cq = u.get("callback_query")
                if cq:
                    if str(cq["message"]["chat"]["id"]) != self.chat_id:
                        continue
                    if cq["message"]["message_id"] == message_id and cq.get("data") in valid:
                        self._answer(cq["id"], "Alındı ✅")
                        self._remove_buttons(message_id)
                        return "choice", cq["data"]
                    self._answer(cq["id"], "Bu buton artık geçerli değil.")
                    continue
                msg = u.get("message") or {}
                if str(msg.get("chat", {}).get("id")) != self.chat_id:
                    continue
                media = msg.get("video") or msg.get("animation")
                doc = msg.get("document") or {}
                if not media and doc.get("mime_type", "").startswith("video/"):
                    media = doc
                if not media:
                    continue
                if media.get("file_size", 0) > 20 * 1024 * 1024:
                    self.send("⚠️ Klip 20 MB'dan büyük, Telegram botları bunu indiremiyor. "
                              "Daha kısa/küçük bir klip gönder.")
                    continue
                info = self._req("getFile", file_id=media["file_id"])
                r = requests.get(f"https://api.telegram.org/file/bot{self.token}/{info['file_path']}",
                                 timeout=180)
                r.raise_for_status()
                dest.write_bytes(r.content)
                self._remove_buttons(message_id)
                return "video", dest
        self._remove_buttons(message_id)
        return None, None

    def _answer(self, cq_id, text):
        try:
            self._req("answerCallbackQuery", callback_query_id=cq_id, text=text)
        except RuntimeError:
            pass

    def _remove_buttons(self, message_id):
        try:
            self._req("editMessageReplyMarkup", chat_id=self.chat_id,
                      message_id=message_id, reply_markup={"inline_keyboard": []})
        except RuntimeError:
            pass
