# 🤖 NOVA v2 — Personal AI Telegram Coach
### IST Reminders • Calls You By Name • Daily Motivation • Free Hosting

---

## ✨ NEW IN V2

- 🇮🇳 **Indian Standard Time (IST)** — all reminders fire in your timezone
- 👤 **Calls you by name** everywhere — feels like a real friend
- ⏰ **Smart time parsing** — say "at 9pm" or "tomorrow at 10am" in any task
- 📅 **Auto reminders** — NOVA messages you when a task is due
- 🌅 **Daily scheduled messages:**
  - 8:00 AM — Good morning + today's tasks
  - 1:00 PM — Lunch hour check-in (if you have tasks)
  - 9:00 PM — Evening wind-down
- 💾 **SQLite database** — tasks survive bot restarts

---

## 🕐 HOW TO ADD REMINDERS

Just include a time when adding a task:

| What you type | What NOVA does |
|---------------|---------------|
| `/add Call dentist at 3pm` | Reminds you at 3:00 PM IST today |
| `/add Submit report tomorrow at 9am` | Reminds tomorrow at 9:00 AM IST |
| `/add Take medicine in 2 hours` | Reminds in 2 hours from now |
| `/remind Call mom at 7pm` | Dedicated reminder command |

---

## 🛠️ SETUP (~15 minutes, all FREE)

### Step 1: Get Telegram Token
1. Open Telegram → search **@BotFather**
2. Send `/newbot` → follow steps
3. Copy your token

### Step 2: Get Free Anthropic API Key
1. Go to **https://console.anthropic.com**
2. Sign up → API Keys → Create Key
3. Copy it (starts with `sk-ant-...`)

### Step 3: Deploy FREE on Render

1. Sign up at **https://render.com** (free, no credit card)
2. New → **Worker Service**
3. Connect GitHub OR use "Manual Deploy"
4. Upload: `bot.py`, `requirements.txt`, `render.yaml`
5. Set Environment Variables:

| Key | Value |
|-----|-------|
| `TELEGRAM_TOKEN` | from BotFather |
| `ANTHROPIC_API_KEY` | from Anthropic |

6. Under Settings → Add a **Disk** (for SQLite):
   - Mount Path: `/opt/render/project/src`
   - Size: 1 GB (free tier)
7. Click **Deploy!** ✅

---

## 💬 ALL COMMANDS

| Command | Description |
|---------|-------------|
| `/start` | Main menu |
| `/add <task>` | Add task (include time for reminder) |
| `/tasks` | View all your tasks |
| `/done <id>` | Mark task complete (+XP) |
| `/remind <task> at <time>` | Set a standalone reminder |
| `/clear` | Clear all active tasks |
| `/progress` | Your XP, level, streak |
| `/checkin` | Daily mood check-in |
| `/motivate` | AI motivation boost |
| `/help` | Show this list |

---

## 🏆 LEVELING SYSTEM

| XP | Level | Title |
|----|-------|-------|
| 0 | 1 | Starter |
| 200 | 2 | Grinder |
| 400 | 3 | Focused |
| 600 | 4 | Warrior |
| 800 | 5 | Champion |
| 1000 | 6 | Legend |
| 1200 | 7 | Unstoppable |
| 1400+ | 8 | GOD MODE |

XP per task: 🔴 High = +50 | 🟡 Medium = +30 | 🟢 Low = +15

---

## ❓ TROUBLESHOOTING

**Bot not sending daily messages?**
→ Make sure you deployed as a **Worker** (not Web Service) on Render

**Reminders not firing?**
→ Check your time format: `at 9pm`, `at 9:30am`, `tomorrow at 10am`, `in 2 hours`

**Tasks lost after restart?**
→ Make sure the Render Disk is attached at `/opt/render/project/src`

---

*Built with Python • python-telegram-bot • Claude AI (Anthropic) • SQLite*
