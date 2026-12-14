"""理想のポモドーロタイマー

- 作業時間・休憩時間を自由に設定できる
- 作業が1回終わるごとに回数を記録する (data.json に保存)
- 「やること」に一言メモを書いておくと、作業終了時に一緒に記録される
- 作業・休憩が終わったら ntfy でスマホにも通知する (オン/オフ切り替え可)
- 動いている途中でも、残り時間を 1 分ずつ増やしたり減らしたりできる
"""

import json
import threading
import time
import tkinter as tk
import urllib.request
from datetime import date, datetime
from pathlib import Path
from tkinter import messagebox

DATA_FILE = Path(__file__).with_name("data.json")

DEFAULT_DATA = {
    "settings": {
        "work_minutes": 25,
        "break_minutes": 5,
        "phone_notify": True,  # スマホ (ntfy) に通知するか
        "ntfy_topic": "ntfy1",  # ntfy の購読トピック名
    },
    "records": {},  # "YYYY-MM-DD": 回数
    "logs": [],  # {"date", "time", "minutes", "memo"} 作業1回ごとの記録
}

TODAY_LOG_LINES = 5  # 画面に出す今日のメモの件数

COLORS = {
    "work": "#d9534f",
    "break": "#5cb85c",
    "bg": "#fafafa",
}


def load_data():
    if DATA_FILE.exists():
        try:
            data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
            settings = data.setdefault("settings", {})
            for key, value in DEFAULT_DATA["settings"].items():
                settings.setdefault(key, value)
            data.setdefault("records", {})
            data.setdefault("logs", [])
            return data
        except (json.JSONDecodeError, OSError):
            pass
    return json.loads(json.dumps(DEFAULT_DATA))


def save_data(data):
    DATA_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


class PomodoroApp:
    def __init__(self, root):
        self.root = root
        self.data = load_data()

        self.mode = "work"  # "work" or "break"
        self.running = False
        self.remaining = 0.0  # 残り秒数
        self.end_time = None  # 実行中の終了予定時刻 (time.monotonic 基準)
        self.job = None
        self.adjusted = 0.0  # 今のフェーズで ±1分 ボタンで足し引きした秒数

        root.title("ポモドーロタイマー")
        root.configure(bg=COLORS["bg"], padx=24, pady=20)
        root.resizable(False, False)

        self._build_ui()
        self.reset()
        self._update_records()

        root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ---------- UI ----------
    def _build_ui(self):
        bg = COLORS["bg"]

        self.mode_label = tk.Label(self.root, font=("Yu Gothic UI", 16, "bold"), bg=bg)
        self.mode_label.pack()

        self.time_label = tk.Label(self.root, font=("Consolas", 56, "bold"), bg=bg)
        self.time_label.pack(pady=(4, 8))

        # やること (一言メモ)
        memo_row = tk.Frame(self.root, bg=bg)
        memo_row.pack(pady=(0, 12))
        tk.Label(memo_row, text="やること", bg=bg).pack(side="left")
        self.memo_var = tk.StringVar()
        memo_entry = tk.Entry(memo_row, textvariable=self.memo_var, width=26,
                              font=("Yu Gothic UI", 11))
        memo_entry.pack(side="left", padx=(6, 0))
        memo_entry.bind("<Return>", lambda _: self.root.focus())

        # ボタン
        btns = tk.Frame(self.root, bg=bg)
        btns.pack()
        self.start_btn = tk.Button(btns, text="開始", width=8, command=self.toggle)
        self.start_btn.grid(row=0, column=0, padx=4)
        tk.Button(btns, text="リセット", width=8, command=self.reset).grid(row=0, column=1, padx=4)
        tk.Button(btns, text="スキップ", width=8, command=self.skip).grid(row=0, column=2, padx=4)
        tk.Button(btns, text="−1分", width=8, command=lambda: self.adjust(-60)).grid(
            row=1, column=0, padx=4, pady=(6, 0))
        tk.Button(btns, text="＋1分", width=8, command=lambda: self.adjust(60)).grid(
            row=1, column=2, padx=4, pady=(6, 0))

        # 設定
        settings = tk.LabelFrame(self.root, text="時間設定 (分)", bg=bg, padx=10, pady=6)
        settings.pack(fill="x", pady=(16, 8))

        s = self.data["settings"]
        self.work_var = tk.StringVar(value=str(s["work_minutes"]))
        self.break_var = tk.StringVar(value=str(s["break_minutes"]))

        tk.Label(settings, text="作業", bg=bg).grid(row=0, column=0, sticky="w")
        tk.Spinbox(settings, from_=1, to=180, width=5, textvariable=self.work_var,
                   command=self.on_settings_changed).grid(row=0, column=1, padx=(4, 16))
        tk.Label(settings, text="休憩", bg=bg).grid(row=0, column=2, sticky="w")
        tk.Spinbox(settings, from_=1, to=180, width=5, textvariable=self.break_var,
                   command=self.on_settings_changed).grid(row=0, column=3, padx=4)

        for var in (self.work_var, self.break_var):
            var.trace_add("write", lambda *_: self.on_settings_changed())

        self.phone_var = tk.BooleanVar(value=bool(s["phone_notify"]))
        tk.Checkbutton(settings, text="スマホにも通知", variable=self.phone_var, bg=bg,
                       command=self.on_phone_changed).grid(row=1, column=0, columnspan=4,
                                                          sticky="w", pady=(6, 0))

        # 記録
        self.records_label = tk.Label(self.root, font=("Yu Gothic UI", 11), bg=bg)
        self.records_label.pack(pady=(4, 0))

        # 今日やったこと
        self.log_label = tk.Label(self.root, font=("Yu Gothic UI", 10), bg=bg,
                                  fg="#555", justify="left", anchor="w")
        self.log_label.pack(fill="x", pady=(6, 0))

    # ---------- 設定 ----------
    def _minutes(self, var, default):
        try:
            value = float(var.get())
            return value if value > 0 else default
        except ValueError:
            return default

    def work_seconds(self):
        return self._minutes(self.work_var, 25) * 60

    def break_seconds(self):
        return self._minutes(self.break_var, 5) * 60

    def on_settings_changed(self):
        s = self.data["settings"]
        s["work_minutes"] = self._minutes(self.work_var, s["work_minutes"])
        s["break_minutes"] = self._minutes(self.break_var, s["break_minutes"])
        # 動いていなければ、表示中のタイマーも新しい設定に合わせる
        # (±1分 で手動調整したあとは、その調整を消さないよう上書きしない)
        if not self.running and self.end_time is None and not self.adjusted:
            self.remaining = self.work_seconds() if self.mode == "work" else self.break_seconds()
            self._render()

    def on_phone_changed(self):
        self.data["settings"]["phone_notify"] = self.phone_var.get()
        save_data(self.data)

    # ---------- タイマー操作 ----------
    def toggle(self):
        if self.running:
            self.pause()
        else:
            self.start()

    def start(self):
        self.running = True
        self.end_time = time.monotonic() + self.remaining
        self.start_btn.config(text="一時停止")
        self._tick()

    def pause(self):
        self.running = False
        if self.job:
            self.root.after_cancel(self.job)
            self.job = None
        self.remaining = max(0.0, self.end_time - time.monotonic())
        self.start_btn.config(text="再開")

    def adjust(self, seconds):
        """残り時間を増減する。動いている途中でも止まっていても使える"""
        if self.running:
            remaining = max(0.0, self.end_time - time.monotonic())
        else:
            remaining = self.remaining
        new_remaining = max(0.0, remaining + seconds)
        self.adjusted += new_remaining - remaining
        self.remaining = new_remaining
        if self.running:
            self.end_time = time.monotonic() + new_remaining
        self._render()

    def reset(self):
        self._stop()
        self.adjusted = 0.0
        self.mode = "work"
        self.remaining = self.work_seconds()
        self.start_btn.config(text="開始")
        self._render()

    def skip(self):
        """現在のフェーズを記録せずに次へ進める"""
        self._switch_mode(record=False)

    def _stop(self):
        self.running = False
        self.end_time = None
        if self.job:
            self.root.after_cancel(self.job)
            self.job = None

    def _tick(self):
        self.remaining = max(0.0, self.end_time - time.monotonic())
        self._render()
        if self.remaining <= 0:
            self._finish()
        else:
            self.job = self.root.after(200, self._tick)

    def _finish(self):
        finished_work = self.mode == "work"
        self._switch_mode(record=finished_work)
        self._notify("作業終了！休憩しましょう。" if finished_work else "休憩終了！作業に戻りましょう。")

    def _switch_mode(self, record):
        self._stop()
        if record:
            now = datetime.now()
            today = now.date().isoformat()
            self.data["records"][today] = self.data["records"].get(today, 0) + 1
            self.data["logs"].append({
                "date": today,
                "time": now.strftime("%H:%M"),
                # ±1分 の調整も反映した、実際の作業時間
                "minutes": round((self.work_seconds() + self.adjusted) / 60, 1),
                "memo": self.memo_var.get().strip(),
            })
            save_data(self.data)
            self._update_records()
        self.adjusted = 0.0
        self.mode = "break" if self.mode == "work" else "work"
        self.remaining = self.work_seconds() if self.mode == "work" else self.break_seconds()
        self.start_btn.config(text="開始")
        self._render()

    # ---------- 表示 ----------
    def _render(self):
        total = int(self.remaining + 0.999)  # 切り上げ表示
        m, s = divmod(total, 60)
        color = COLORS[self.mode]
        self.time_label.config(text=f"{m:02d}:{s:02d}", fg=color)
        self.mode_label.config(text="作業中" if self.mode == "work" else "休憩中", fg=color)

    def _update_records(self):
        records = self.data["records"]
        today = records.get(date.today().isoformat(), 0)
        total = sum(records.values())
        self.records_label.config(text=f"今日: {today} 回　／　合計: {total} 回")

        today_logs = [log for log in self.data["logs"] if log["date"] == date.today().isoformat()]
        lines = [f"{log['time']}  {log['memo'] or '(メモなし)'}"
                 for log in today_logs[-TODAY_LOG_LINES:]]
        if len(today_logs) > TODAY_LOG_LINES:
            lines.insert(0, f"…ほか {len(today_logs) - TODAY_LOG_LINES} 件")
        self.log_label.config(text="\n".join(lines))
        self.log_label.pack_configure(pady=(6, 0) if lines else 0)

    def _notify(self, message):
        if self.phone_var.get():
            self._send_phone(message)
        self.root.bell()
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(100, lambda: self.root.attributes("-topmost", False))
        messagebox.showinfo("ポモドーロタイマー", message, parent=self.root)

    def _send_phone(self, message):
        """ntfy でスマホに通知する。通信待ちで画面が固まらないよう別スレッドで送る"""
        topic = str(self.data["settings"].get("ntfy_topic", "")).strip()
        if not topic:
            return

        # iPhone は同じ文面が続くと鳴らないことがあるので、時刻と今日の回数を足して毎回変える
        now = datetime.now()
        count = self.data["records"].get(now.date().isoformat(), 0)
        message = f"{message}（{now.strftime('%H:%M')}・今日の作業{count}回）"

        def send():
            try:
                request = urllib.request.Request(
                    f"https://ntfy.sh/{topic}",
                    data=message.encode("utf-8"),
                    method="POST",
                )
                with urllib.request.urlopen(request, timeout=10):
                    pass
            except Exception:
                pass  # 通信に失敗してもタイマーは止めない

        threading.Thread(target=send, daemon=True).start()

    def on_close(self):
        save_data(self.data)
        self.root.destroy()


def main():
    root = tk.Tk()
    PomodoroApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
