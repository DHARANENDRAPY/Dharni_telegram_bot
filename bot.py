import os
import re
import json
import random
import asyncio
import sqlite3
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    ContextTypes, filters
)
from groq import Groq

# ─── CONFIG ──────────────────────────────────────────────────────────────────
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
GROQ_API_KEY   = os.environ.get("GROQ_API_KEY")
IST = ZoneInfo("Asia/Kolkata")

client = Groq(api_key=GROQ_API_KEY)

# ─── DATABASE (SQLite — persists on Render disk / Railway volume) ─────────────
DB_PATH = "nova.db"

def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS users (
        user_id   INTEGER PRIMARY KEY,
        name      TEXT DEFAULT 'friend',
        xp        INTEGER DEFAULT 0,
        level     INTEGER DEFAULT 1,
        streak    INTEGER DEFAULT 0,
        mood      TEXT DEFAULT 'neutral',
        last_seen TEXT,
        history   TEXT DEFAULT '[]'
    )""")
    c.execute("""CREATE TABLE IF NOT EXISTS tasks (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id     INTEGER,
        text        TEXT,
        priority    TEXT DEFAULT 'medium',
        remind_at   TEXT,
        done        INTEGER DEFAULT 0,
        created_at  TEXT,
        completed_at TEXT
    )""")
    conn.commit()
    conn.close()

def get_user(user_id):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT * FROM users WHERE user_id=?", (user_id,))
    row = c.fetchone()
    conn.close()
    if row:
        return {
            "user_id": row[0], "name": row[1], "xp": row[2], "level": row[3],
            "streak": row[4], "mood": row[5], "last_seen": row[6],
            "history": json.loads(row[7])
        }
    return None

def upsert_user(user_id, name):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""INSERT INTO users (user_id, name) VALUES (?,?)
                 ON CONFLICT(user_id) DO UPDATE SET name=excluded.name""",
              (user_id, name))
    conn.commit()
    conn.close()

def update_user_field(user_id, **kwargs):
    if not kwargs:
        return
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    for key, val in kwargs.items():
        if key == "history":
            val = json.dumps(val)
        c.execute(f"UPDATE users SET {key}=? WHERE user_id=?", (val, user_id))
    conn.commit()
    conn.close()

def get_tasks(user_id, done=0):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT * FROM tasks WHERE user_id=? AND done=?", (user_id, done))
    rows = c.fetchall()
    conn.close()
    return [{"id": r[0], "user_id": r[1], "text": r[2], "priority": r[3],
             "remind_at": r[4], "done": r[5], "created_at": r[6], "completed_at": r[7]}
            for r in rows]

def add_task_db(user_id, text, priority="medium", remind_at=None):
    now = datetime.now(IST).isoformat()
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("INSERT INTO tasks (user_id, text, priority, remind_at, created_at) VALUES (?,?,?,?,?)",
              (user_id, text, priority, remind_at, now))
    task_id = c.lastrowid
    conn.commit()
    conn.close()
    return task_id

def complete_task_db(task_id):
    now = datetime.now(IST).isoformat()
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("UPDATE tasks SET done=1, completed_at=? WHERE id=?", (now, task_id))
    conn.commit()
    conn.close()

def get_due_reminders():
    """Get tasks with remind_at <= now (IST) that are not done and not yet sent"""
    now_str = datetime.now(IST).strftime("%Y-%m-%dT%H:%M")
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""SELECT t.id, t.user_id, t.text, t.priority, t.remind_at, u.name
                 FROM tasks t JOIN users u ON t.user_id = u.user_id
                 WHERE t.done=0 AND t.remind_at IS NOT NULL
                 AND substr(t.remind_at,1,16) <= ?""", (now_str,))
    rows = c.fetchall()
    conn.close()
    return rows

def clear_reminder(task_id):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("UPDATE tasks SET remind_at=NULL WHERE id=?", (task_id,))
    conn.commit()
    conn.close()

def get_all_users():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT user_id, name FROM users")
    rows = c.fetchall()
    conn.close()
    return rows

# ─── HELPERS ─────────────────────────────────────────────────────────────────
def get_level_title(level):
    titles = ["Starter", "Grinder", "Focused", "Warrior", "Champion", "Legend", "Unstoppable", "GOD MODE"]
    return titles[min(level - 1, len(titles) - 1)]

def ist_now():
    return datetime.now(IST)

def parse_time_from_text(text):
    """
    Parses time/date from natural language and returns IST datetime string.
    Supports:
      - "at 9pm", "at 9:30am", "at 14:00"
      - "tomorrow at 9am"
      - "in 2 hours", "in 30 minutes"
    Returns ISO string or None.
    """
    now = ist_now()
    text_lower = text.lower()

    # "in X hours/minutes"
    m = re.search(r'in (\d+)\s*(hour|hr|minute|min)', text_lower)
    if m:
        val = int(m.group(1))
        unit = m.group(2)
        if "hour" in unit or "hr" in unit:
            return (now + timedelta(hours=val)).strftime("%Y-%m-%dT%H:%M")
        else:
            return (now + timedelta(minutes=val)).strftime("%Y-%m-%dT%H:%M")

    # "tomorrow at HH:MM"
    is_tomorrow = "tomorrow" in text_lower
    base = now + timedelta(days=1) if is_tomorrow else now

    # "at 9pm" / "at 9:30 am" / "at 14:00"
    m = re.search(r'at (\d{1,2})(?::(\d{2}))?\s*(am|pm)?', text_lower)
    if m:
        hour = int(m.group(1))
        minute = int(m.group(2)) if m.group(2) else 0
        period = m.group(3)
        if period == "pm" and hour != 12:
            hour += 12
        elif period == "am" and hour == 12:
            hour = 0
        remind_dt = base.replace(hour=hour, minute=minute, second=0, microsecond=0)
        # if time already passed today, push to next day
        if remind_dt <= now and not is_tomorrow:
            remind_dt += timedelta(days=1)
        return remind_dt.strftime("%Y-%m-%dT%H:%M")

    return None

SYSTEM_PROMPT = """You are NOVA — an elite AI life coach, task manager, and motivator on Telegram.

Your personality:
- You ALWAYS address the user by their first name naturally — not every sentence, but regularly
- Talk like a brilliant, warm friend who genuinely cares — NOT a corporate chatbot
- Be direct, real, emotionally intelligent, casually funny when fitting
- Celebrate wins like you actually mean it — get hyped
- Be honest about hard truths with kindness
- Vary responses — never sound robotic or scripted
- Occasionally use light Indian expressions or references if appropriate (chai, yaar, etc.)

Rules:
- Responses: 2-4 short paragraphs max
- Never say "Certainly!", "Of course!", "Sure thing!" — those are bot phrases
- Use emojis sparingly and only when they add meaning
- Sound like a human who's genuinely rooting for them
- Always use the user's actual name when encouraging them"""

async def ask_nova(user_id, user_message):
    user = get_user(user_id)
    if not user:
        return "Hey! Start with /start first so I know who you are 😊"

    history = user.get("history", [])
    tasks = get_tasks(user_id)
    
    task_context = ""
    if tasks:
        task_list = "\n".join([f"- [{t['priority'].upper()}] {t['text']}" +
                               (f" (remind: {t['remind_at']})" if t['remind_at'] else "")
                               for t in tasks])
        task_context = f"\n\nUser's pending tasks:\n{task_list}"

    task_context += (f"\n\nUser's name: {user['name']}\n"
                     f"Level {user['level']} ({get_level_title(user['level'])}), "
                     f"{user['streak']}-day streak, {user['xp']} XP total")

    messages = history[-10:] + [{"role": "user", "content": user_message}]

    response = client.chat.completions.create(
        model="llama3-70b-8192",
        max_tokens=500,
        messages=[{"role": "system", "content": SYSTEM_PROMPT + task_context}] + messages
    )
    reply = response.choices[0].message.content

    # Update history
    history.append({"role": "user", "content": user_message})
    history.append({"role": "assistant", "content": reply})
    if len(history) > 30:
        history = history[-30:]
    update_user_field(user_id, history=history)

    return reply

# ─── SCHEDULED JOBS ──────────────────────────────────────────────────────────

async def check_reminders(context):
    """Runs every minute — fires task reminders in IST"""
    due = get_due_reminders()
    for (task_id, user_id, task_text, priority, remind_at, name) in due:
        try:
            priority_emoji = {"high": "🔴", "medium": "🟡", "low": "🟢"}.get(priority, "🟡")
            prompt = (f"Send {name} a friendly but firm reminder about this task: '{task_text}'. "
                      f"Use their name. Be warm, human, 2 sentences max.")
            reply = await ask_nova(user_id, prompt)
            msg = f"⏰ **Reminder, {name}!**\n\n{priority_emoji} {task_text}\n\n{reply}"
            await context.bot.send_message(chat_id=user_id, text=msg, parse_mode="Markdown")
            clear_reminder(task_id)
        except Exception as e:
            print(f"Reminder error for {user_id}: {e}")

async def morning_checkin(context):
    """8:00 AM IST — good morning message to all users"""
    all_users = get_all_users()
    for (user_id, name) in all_users:
        try:
            tasks = get_tasks(user_id)
            task_count = len(tasks)
            prompt = (f"It's 8 AM in India. Give {name} a short, energetic good morning message. "
                      f"They have {task_count} tasks pending today. "
                      f"Use their name. Be human, warm, motivating. Max 3 sentences.")
            reply = await ask_nova(user_id, prompt)
            keyboard = [[
                InlineKeyboardButton("📋 My Tasks", callback_data="view_tasks"),
                InlineKeyboardButton("💪 Let's go!", callback_data="motivate")
            ]]
            await context.bot.send_message(
                chat_id=user_id, text=f"🌅 {reply}",
                reply_markup=InlineKeyboardMarkup(keyboard)
            )
        except Exception as e:
            print(f"Morning msg error for {user_id}: {e}")

async def evening_checkin(context):
    """9:00 PM IST — evening wind-down"""
    all_users = get_all_users()
    for (user_id, name) in all_users:
        try:
            tasks = get_tasks(user_id)
            done = get_tasks(user_id, done=1)
            prompt = (f"It's 9 PM in India. Give {name} a warm evening message. "
                      f"They still have {len(tasks)} tasks pending and completed some today. "
                      f"Be encouraging, not guilt-tripping. Use their name. Max 3 sentences.")
            reply = await ask_nova(user_id, prompt)
            await context.bot.send_message(chat_id=user_id, text=f"🌙 {reply}")
        except Exception as e:
            print(f"Evening msg error for {user_id}: {e}")

async def midday_boost(context):
    """1:00 PM IST — lunch hour motivation"""
    all_users = get_all_users()
    for (user_id, name) in all_users:
        try:
            tasks = get_tasks(user_id)
            if not tasks:
                continue  # no tasks, skip
            prompt = (f"It's 1 PM in India — lunch break. Give {name} a quick mid-day check-in. "
                      f"They have {len(tasks)} tasks. Remind them gently to stay on track. "
                      f"Be casual like a friend texting. Max 2 sentences.")
            reply = await ask_nova(user_id, prompt)
            await context.bot.send_message(chat_id=user_id, text=f"☀️ {reply}")
        except Exception as e:
            print(f"Midday msg error for {user_id}: {e}")

# ─── COMMANDS ────────────────────────────────────────────────────────────────

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    name = update.effective_user.first_name
    upsert_user(user_id, name)

    keyboard = [
        [InlineKeyboardButton("📋 My Tasks", callback_data="view_tasks"),
         InlineKeyboardButton("➕ Add Task", callback_data="prompt_add")],
        [InlineKeyboardButton("🏆 Progress", callback_data="progress"),
         InlineKeyboardButton("💪 Motivate Me", callback_data="motivate")],
        [InlineKeyboardButton("🌅 Daily Check-in", callback_data="checkin"),
         InlineKeyboardButton("❓ Help", callback_data="help")]
    ]
    await update.message.reply_text(
        f"Hey {name}! 👋 I'm **NOVA** — your personal AI coach.\n\n"
        f"I'll remind you of your tasks (Indian Standard Time 🇮🇳), keep you motivated, "
        f"and actually *use your name* like a real friend would.\n\n"
        f"What are we crushing today, {name}?",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode="Markdown"
    )

async def add_task_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    name = update.effective_user.first_name
    upsert_user(user_id, name)
    user = get_user(user_id)
    args = context.args

    if not args:
        await update.message.reply_text(
            f"Tell me the task, {name}! Examples:\n\n"
            "`/add Call dentist`\n"
            "`/add Submit report at 5pm`\n"
            "`/add Buy groceries tomorrow at 10am`\n"
            "`/add urgent Fix the bug in 2 hours`",
            parse_mode="Markdown"
        )
        return

    task_text = " ".join(args)

    # Priority detection
    priority = "medium"
    if any(w in task_text.lower() for w in ["urgent", "asap", "critical", "important", "must"]):
        priority = "high"
    elif any(w in task_text.lower() for w in ["maybe", "someday", "eventually", "later"]):
        priority = "low"

    # Time detection
    remind_at = parse_time_from_text(task_text)

    task_id = add_task_db(user_id, task_text, priority, remind_at)
    update_user_field(user_id, xp=(user["xp"] + 10))

    priority_emoji = {"high": "🔴", "medium": "🟡", "low": "🟢"}[priority]
    tasks = get_tasks(user_id)

    if remind_at:
        dt = datetime.fromisoformat(remind_at)
        time_str = dt.strftime("%d %b, %I:%M %p IST")
        reminder_line = f"\n⏰ I'll remind you at **{time_str}**"
    else:
        reminder_line = "\n_(No time detected — add 'at 5pm' or 'tomorrow at 9am' for a reminder)_"

    await update.message.reply_text(
        f"✅ Got it, {name}!\n\n"
        f"{priority_emoji} **{task_text}**{reminder_line}\n\n"
        f"You've got {len(tasks)} task(s) active. You've got this! 💪",
        parse_mode="Markdown"
    )

async def view_tasks_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    user = get_user(user_id)
    if not user:
        await (update.message or update.callback_query.message).reply_text("Use /start first!")
        return

    tasks = get_tasks(user_id)
    msg_obj = update.message or update.callback_query.message

    if not tasks:
        await msg_obj.reply_text(
            f"Your list is empty, {user['name']} 🎉\n\n"
            "Either you're absolutely crushing it, or it's time to add some goals!\n"
            "Use `/add <task>` to get started.",
            parse_mode="Markdown"
        )
        return

    priority_emoji = {"high": "🔴", "medium": "🟡", "low": "🟢"}
    order = {"high": 0, "medium": 1, "low": 2}
    sorted_tasks = sorted(tasks, key=lambda t: order.get(t["priority"], 1))

    msg = f"📋 **{user['name']}'s Tasks** ({len(sorted_tasks)} active)\n\n"
    for t in sorted_tasks:
        reminder = ""
        if t["remind_at"]:
            dt = datetime.fromisoformat(t["remind_at"])
            reminder = f" ⏰ {dt.strftime('%d %b %I:%M %p')}"
        msg += f"{priority_emoji.get(t['priority'], '🟡')} `#{t['id']}` {t['text']}{reminder}\n"

    done_count = len(get_tasks(user_id, done=1))
    msg += f"\n✅ Completed: {done_count} tasks\nUse `/done <id>` to check off a task."

    await msg_obj.reply_text(msg, parse_mode="Markdown")

async def done_task_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    user = get_user(user_id)
    if not user:
        await update.message.reply_text("Use /start first!")
        return

    args = context.args
    if not args:
        await update.message.reply_text(f"Which task, {user['name']}? Use `/done <task id>`\nSee IDs with /tasks", parse_mode="Markdown")
        return

    try:
        task_id = int(args[0])
    except ValueError:
        await update.message.reply_text("Give me the task number, like `/done 3`", parse_mode="Markdown")
        return

    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT * FROM tasks WHERE id=? AND user_id=? AND done=0", (task_id, user_id))
    row = c.fetchone()
    conn.close()

    if not row:
        await update.message.reply_text(f"Hmm, can't find task #{task_id}, {user['name']}. Check `/tasks` for the right ID.", parse_mode="Markdown")
        return

    task = {"id": row[0], "text": row[2], "priority": row[3]}
    complete_task_db(task_id)

    xp_gain = {"high": 50, "medium": 30, "low": 15}.get(task["priority"], 30)
    new_xp = user["xp"] + xp_gain
    new_streak = user["streak"] + 1
    new_level = 1 + new_xp // 200
    leveled_up = new_level > user["level"]
    update_user_field(user_id, xp=new_xp, streak=new_streak, level=new_level)

    celebrations = [
        f"That's what I'm talking about, {user['name']}! 🔥",
        f"Let's go {user['name']}! You're on a roll 🚀",
        f"Done! You're making it look easy, {user['name']} ⚡",
        f"YES {user['name']}! Another one bites the dust 💪",
        f"Nailed it, {user['name']} 😤 Keep going!"
    ]

    msg = (f"{random.choice(celebrations)}\n\n"
           f"✅ **{task['text']}**\n"
           f"+{xp_gain} XP  |  🔥 {new_streak}-day streak")

    if leveled_up:
        msg += f"\n\n🎉 **LEVEL UP, {user['name']}!** You're now Level {new_level} — *{get_level_title(new_level)}* 🏆"

    await update.message.reply_text(msg, parse_mode="Markdown")

async def progress_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    user = get_user(user_id)
    if not user:
        await (update.message or update.callback_query.message).reply_text("Use /start first!")
        return

    xp_in_level = user["xp"] % 200
    bar = "█" * int(xp_in_level / 20) + "░" * (10 - int(xp_in_level / 20))
    tasks = get_tasks(user_id)
    done = get_tasks(user_id, done=1)

    msg = (f"🏆 **{user['name']}'s Progress**\n\n"
           f"👤 Level {user['level']} — *{get_level_title(user['level'])}*\n"
           f"⚡ Total XP: {user['xp']}\n"
           f"[{bar}] {xp_in_level}/200 to next level\n\n"
           f"🔥 Streak: {user['streak']} days\n"
           f"✅ Completed: {len(done)} tasks\n"
           f"📋 Active: {len(tasks)} tasks")

    await (update.message or update.callback_query.message).reply_text(msg, parse_mode="Markdown")

async def motivate_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    user = get_user(user_id)
    if not user:
        await (update.message or update.callback_query.message).reply_text("Use /start first!")
        return

    tasks = get_tasks(user_id)
    prompt = (f"Give {user['name']} a powerful, personal motivational message. "
              f"They have {len(tasks)} pending tasks and a {user['streak']}-day streak. "
              f"Use their name. Make it real and human — not cheesy. 3-4 sentences.")
    await context.bot.send_chat_action(
        chat_id=(update.effective_chat or update.callback_query.message.chat).id,
        action="typing"
    )
    reply = await ask_nova(user_id, prompt)
    await (update.message or update.callback_query.message).reply_text(reply)

async def checkin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    user = get_user(user_id)
    if not user:
        await (update.message or update.callback_query.message).reply_text("Use /start first!")
        return

    now = ist_now()
    hour = now.hour
    if hour < 12:
        greeting = "Good morning"
    elif hour < 17:
        greeting = "Good afternoon"
    else:
        greeting = "Good evening"

    keyboard = [
        [InlineKeyboardButton("🔥 Energized", callback_data="mood_great"),
         InlineKeyboardButton("😐 Meh / Okay", callback_data="mood_neutral")],
        [InlineKeyboardButton("😴 Tired", callback_data="mood_tired"),
         InlineKeyboardButton("😰 Overwhelmed", callback_data="mood_stressed")]
    ]
    await (update.message or update.callback_query.message).reply_text(
        f"{greeting}, **{user['name']}**! How are you feeling right now? 💭",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode="Markdown"
    )

async def remind_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Set a standalone reminder: /remind Call mom at 7pm"""
    user_id = update.effective_user.id
    name = update.effective_user.first_name
    upsert_user(user_id, name)
    args = context.args

    if not args:
        await update.message.reply_text(
            f"What should I remind you about, {name}?\n\n"
            "Examples:\n`/remind Call mom at 7pm`\n`/remind Take medicine at 8am`\n`/remind Submit form tomorrow at 11am`",
            parse_mode="Markdown"
        )
        return

    text = " ".join(args)
    remind_at = parse_time_from_text(text)

    if not remind_at:
        await update.message.reply_text(
            f"I didn't catch a time in that, {name} 🤔\n\n"
            "Try adding a time like:\n`/remind Call mom at 7pm`\n`/remind Meeting in 2 hours`",
            parse_mode="Markdown"
        )
        return

    add_task_db(user_id, text, priority="medium", remind_at=remind_at)
    dt = datetime.fromisoformat(remind_at)
    time_str = dt.strftime("%d %b %Y, %I:%M %p IST")

    await update.message.reply_text(
        f"⏰ Done, {name}! I'll remind you:\n\n**{text}**\n\n📅 {time_str}",
        parse_mode="Markdown"
    )

async def clear_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    user = get_user(user_id)
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("DELETE FROM tasks WHERE user_id=? AND done=0", (user_id,))
    count = c.rowcount
    conn.commit()
    conn.close()
    await update.message.reply_text(f"Cleared {count} tasks, {user['name'] if user else 'friend'}. Fresh start! 🧹")

async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = get_user(update.effective_user.id)
    name = user["name"] if user else "friend"
    msg = f"""🤖 **NOVA — Your Commands, {name}**

**Tasks:**
`/add <task>` — Add a task (include time for reminder!)
`/tasks` — View all your tasks
`/done <id>` — Mark a task complete
`/remind <task> at <time>` — Set a quick reminder
`/clear` — Clear all active tasks

**You:**
`/progress` — Your XP, level & streak
`/checkin` — Daily mood check-in
`/motivate` — Get a boost from NOVA
`/start` — Main menu

**⏰ Smart Time Reminders (IST):**
• `at 9pm` / `at 9:30am` / `at 14:00`
• `tomorrow at 10am`
• `in 2 hours` / `in 30 minutes`

**Daily Messages from NOVA:**
🌅 8:00 AM — Good morning + tasks
☀️ 1:00 PM — Lunch hour check-in  
🌙 9:00 PM — Evening wind-down

**Just talk to me naturally!** Say _"I need to finish my report by 5pm"_ and I'll handle it 💬"""
    await update.message.reply_text(msg, parse_mode="Markdown")

# ─── MESSAGE HANDLER ─────────────────────────────────────────────────────────

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    user_id = update.effective_user.id
    name = update.effective_user.first_name
    upsert_user(user_id, name)
    user = get_user(user_id)

    # Natural language task/reminder detection
    task_triggers = ["remind me to", "remind me about", "add task", "i need to", "i have to",
                     "don't forget to", "todo:", "need to", "have to"]
    lower = text.lower()
    for trigger in task_triggers:
        if trigger in lower:
            task_text = lower.split(trigger, 1)[1].strip().capitalize()
            remind_at = parse_time_from_text(text)
            priority = "medium"
            if any(w in text.lower() for w in ["urgent", "asap", "important"]):
                priority = "high"
            task_id = add_task_db(user_id, task_text, priority, remind_at)
            update_user_field(user_id, xp=(user["xp"] + 10))

            reminder_note = ""
            if remind_at:
                dt = datetime.fromisoformat(remind_at)
                reminder_note = f"\n⏰ Reminder set for {dt.strftime('%d %b, %I:%M %p IST')}"

            reply = await ask_nova(user_id, f"I just added '{task_text}' to {name}'s task list. Acknowledge briefly and encourage them. Use their name.")
            await update.message.reply_text(
                f"📝 Added for you, {name}!\n**{task_text}**{reminder_note}\n\n{reply}",
                parse_mode="Markdown"
            )
            return

    # Regular AI conversation
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action="typing")
    reply = await ask_nova(user_id, text)
    await update.message.reply_text(reply)

# ─── BUTTON HANDLER ──────────────────────────────────────────────────────────

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    name = query.from_user.first_name
    upsert_user(user_id, name)
    user = get_user(user_id)
    data = query.data

    if data == "view_tasks":
        await view_tasks_cmd(update, context)
    elif data == "prompt_add":
        await query.message.reply_text(
            f"What do you want to add, {user['name']}?\n\n"
            "Just use `/add <task>` — include a time like `at 5pm` or `tomorrow at 9am` and I'll remind you automatically! ⏰",
            parse_mode="Markdown"
        )
    elif data == "progress":
        await progress_cmd(update, context)
    elif data == "motivate":
        await motivate_cmd(update, context)
    elif data == "checkin":
        await checkin_cmd(update, context)
    elif data == "help":
        # Re-use help but send to callback message
        await query.message.reply_text(
            f"Use /help to see all commands, {user['name']} 📖"
        )
    elif data.startswith("mood_"):
        mood = data.split("_")[1]
        update_user_field(user_id, mood=mood)
        tasks = get_tasks(user_id)

        mood_prompts = {
            "great":   f"User {user['name']} is feeling energized! Give them a punchy message to channel that energy into their {len(tasks)} tasks.",
            "neutral": f"User {user['name']} is feeling okay. Help them get into a productive mindset, grounded and practical.",
            "tired":   f"User {user['name']} is tired. Be understanding, suggest starting small. No toxic positivity. Use their name.",
            "stressed": f"User {user['name']} feels overwhelmed with {len(tasks)} tasks. Be calm, reassuring, help them breathe and prioritize."
        }
        await context.bot.send_chat_action(chat_id=query.message.chat_id, action="typing")
        reply = await ask_nova(user_id, mood_prompts[mood])
        await query.message.reply_text(reply)

# ─── MAIN ────────────────────────────────────────────────────────────────────

def main():
    init_db()
    app = Application.builder().token(TELEGRAM_TOKEN).build()

    # Commands
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("add", add_task_cmd))
    app.add_handler(CommandHandler("tasks", view_tasks_cmd))
    app.add_handler(CommandHandler("done", done_task_cmd))
    app.add_handler(CommandHandler("remind", remind_cmd))
    app.add_handler(CommandHandler("progress", progress_cmd))
    app.add_handler(CommandHandler("motivate", motivate_cmd))
    app.add_handler(CommandHandler("checkin", checkin_cmd))
    app.add_handler(CommandHandler("clear", clear_cmd))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    # ── Scheduled jobs (IST times converted to UTC for APScheduler) ──────────
    jq = app.job_queue

    # Check reminders every 60 seconds
    jq.run_repeating(check_reminders, interval=60, first=10)

    # 8:00 AM IST = 02:30 UTC
    jq.run_daily(morning_checkin, time=datetime.strptime("02:30", "%H:%M").time().replace(tzinfo=ZoneInfo("UTC")))

    # 1:00 PM IST = 07:30 UTC
    jq.run_daily(midday_boost, time=datetime.strptime("07:30", "%H:%M").time().replace(tzinfo=ZoneInfo("UTC")))

    # 9:00 PM IST = 15:30 UTC
    jq.run_daily(evening_checkin, time=datetime.strptime("15:30", "%H:%M").time().replace(tzinfo=ZoneInfo("UTC")))

    print("🚀 NOVA v2 is online — IST reminders active!")
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
