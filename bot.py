# bot.py
import logging, asyncio, random, os
from datetime import datetime
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, ChatPermissions
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, CallbackQueryHandler, ContextTypes, filters
import sqlite3

# ---------------- CONFIG ----------------
TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
DB_PATH = "bot_data.db"
logging.basicConfig(level=logging.INFO)

# ---------------- DATABASE ----------------
conn = sqlite3.connect(DB_PATH, check_same_thread=False)
cursor = conn.cursor()
# Welcome messages
cursor.execute("""CREATE TABLE IF NOT EXISTS welcomes(chat_id INTEGER PRIMARY KEY, text TEXT, image TEXT)""")
# Filters
cursor.execute("""CREATE TABLE IF NOT EXISTS filters(chat_id INTEGER, word TEXT, reply TEXT)""")
# Leaderboard / Invites
cursor.execute("""CREATE TABLE IF NOT EXISTS leaderboard(chat_id INTEGER, user_id INTEGER, invites INTEGER DEFAULT 0, PRIMARY KEY(chat_id, user_id))""")
# Settings
cursor.execute("""CREATE TABLE IF NOT EXISTS settings(chat_id INTEGER PRIMARY KEY, captcha_timeout INTEGER DEFAULT 60, mute_time INTEGER DEFAULT 300, captcha_enabled INTEGER DEFAULT 1, antispam_enabled INTEGER DEFAULT 1)""")
# Member invite tracking
cursor.execute("""CREATE TABLE IF NOT EXISTS members(chat_id INTEGER, user_id INTEGER, invited_by INTEGER, PRIMARY KEY(chat_id,user_id))""")
conn.commit()

# ---------------- MEMORY ----------------
captcha_answers = {}
waiting_welcome = {}
waiting_welcome_image = {}
waiting_filter_add = {}
waiting_filter_remove = {}
chat_members = {}  # chat_id : set(user_id)

# ---------------- HELP TEXT ----------------
HELP_TEXT = """
🛡 Moderation
/ban [reply/username/ID] – Ban a user
/unban [reply/username/ID] – Unban a user
/mute [reply/username/ID] [time] – Mute user
/unmute [reply/username/ID] – Unmute user

🎉 Welcome
/setwelcome – Set welcome message
/setwelcomeimage – Set welcome image

🚫 Filters
/filter <word> <reply> – Add a filter
/removefilter <word> – Remove filter
/delfilters – Delete all filters

🔗 Invites & Leaderboard
/invite – Generate group invite link
/lb or /leaderboard – Show top inviters
/resetlb – Reset leaderboard

👥 Tagging
/tagall – Tag all members

⚙ Configure UI
Welcome, Filters, Protection, Timers

🛡 Protection
Enable/Disable CAPTCHA
Enable/Disable Anti-Spam
Set CAPTCHA timeout
Set default mute duration
"""

# ---------------- HELPERS ----------------
async def is_admin(update: Update):
    user_id = update.effective_user.id
    chat = update.effective_chat
    member = await chat.get_member(user_id)
    return member.status in ["administrator", "creator"]

# ---------------- COMMANDS ----------------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [
        [InlineKeyboardButton("Configure", callback_data="configure")],
        [InlineKeyboardButton("Help", callback_data="help")]
    ]
    await update.message.reply_text("Welcome to NovaZoneXi Bot!", reply_markup=InlineKeyboardMarkup(keyboard))

async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(HELP_TEXT)

# ---------------- CONFIGURE UI ----------------
async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    chat_id = query.message.chat.id
    data = query.data

    # ---------------- HELP ----------------
    if data == "help":
        await query.message.reply_text(HELP_TEXT)

    # ---------------- MAIN CONFIGURE ----------------
    elif data == "configure":
        keyboard = [
            [InlineKeyboardButton("Welcome", callback_data="config_welcome")],
            [InlineKeyboardButton("Filters", callback_data="config_filters")],
            [InlineKeyboardButton("Protection", callback_data="config_protection")],
            [InlineKeyboardButton("Timers", callback_data="config_timers")]
        ]
        await query.message.reply_text("Configure options:", reply_markup=InlineKeyboardMarkup(keyboard))

    # ---------------- WELCOME ----------------
    elif data == "config_welcome":
        keyboard = [
            [InlineKeyboardButton("Set Welcome Message", callback_data="set_welcome")],
            [InlineKeyboardButton("Set Welcome Image", callback_data="set_welcome_image")],
            [InlineKeyboardButton("Back", callback_data="configure")]
        ]
        await query.message.reply_text("Welcome settings:", reply_markup=InlineKeyboardMarkup(keyboard))

    elif data == "set_welcome":
        waiting_welcome[chat_id] = True
        await query.message.reply_text("Send your welcome message now.")

    elif data == "set_welcome_image":
        waiting_welcome_image[chat_id] = True
        await query.message.reply_text("Send your welcome image now.")

    # ---------------- FILTERS ----------------
    elif data == "config_filters":
        keyboard = [
            [InlineKeyboardButton("Add Filter", callback_data="add_filter")],
            [InlineKeyboardButton("Remove Filter", callback_data="remove_filter")],
            [InlineKeyboardButton("Delete All", callback_data="delete_all_filters")],
            [InlineKeyboardButton("Back", callback_data="configure")]
        ]
        await query.message.reply_text("Filters panel:", reply_markup=InlineKeyboardMarkup(keyboard))

    elif data == "add_filter":
        waiting_filter_add[chat_id] = True
        await query.message.reply_text("Send filter as: word reply_text")

    elif data == "remove_filter":
        waiting_filter_remove[chat_id] = True
        await query.message.reply_text("Send word to remove from filter")

    elif data == "delete_all_filters":
        cursor.execute("DELETE FROM filters WHERE chat_id=?", (chat_id,))
        conn.commit()
        await query.message.reply_text("All filters deleted.")

    # ---------------- PROTECTION ----------------
    elif data == "config_protection":
        keyboard = [
            [InlineKeyboardButton("Enable CAPTCHA", callback_data="enable_captcha")],
            [InlineKeyboardButton("Disable CAPTCHA", callback_data="disable_captcha")],
            [InlineKeyboardButton("Enable Anti-Spam", callback_data="enable_antispam")],
            [InlineKeyboardButton("Disable Anti-Spam", callback_data="disable_antispam")],
            [InlineKeyboardButton("Back", callback_data="configure")]
        ]
        await query.message.reply_text("Protection settings:", reply_markup=InlineKeyboardMarkup(keyboard))

    elif data.startswith("enable_") or data.startswith("disable_"):
        setting = data.split("_")[1]
        value = 1 if data.startswith("enable") else 0
        cursor.execute(f"INSERT OR REPLACE INTO settings(chat_id,{setting}) VALUES (?,?)", (chat_id,value))
        conn.commit()
        await query.message.reply_text(f"{setting} updated to {value}")

    # ---------------- TIMERS ----------------
    elif data == "config_timers":
        await query.message.reply_text("Use commands:\n/setcaptchatime <seconds>\n/setmutetime <seconds>")

# ---------------- MESSAGE HANDLER ----------------
async def message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id

    # save member for tagall
    if chat_id not in chat_members:
        chat_members[chat_id] = set()
    chat_members[chat_id].add(user_id)

    # welcome message input
    if waiting_welcome.get(chat_id):
        cursor.execute("REPLACE INTO welcomes(chat_id,text) VALUES (?,?)", (chat_id, update.message.text))
        conn.commit()
        waiting_welcome.pop(chat_id)
        await update.message.reply_text("Welcome message saved.")

    # welcome image input
    elif waiting_welcome_image.get(chat_id):
        if update.message.photo:
            file_id = update.message.photo[-1].file_id
            cursor.execute("REPLACE INTO welcomes(chat_id,image) VALUES (?,?)", (chat_id, file_id))
            conn.commit()
            waiting_welcome_image.pop(chat_id)
            await update.message.reply_text("Welcome image saved.")
        else:
            await update.message.reply_text("Send a photo.")

    # filters add/remove
    elif waiting_filter_add.get(chat_id):
        parts = update.message.text.split(" ", 1)
        if len(parts) == 2:
            word, reply = parts
            cursor.execute("INSERT INTO filters(chat_id,word,reply) VALUES (?,?,?)", (chat_id,word,reply))
            conn.commit()
            await update.message.reply_text(f"Filter '{word}' added.")
        waiting_filter_add.pop(chat_id)

    elif waiting_filter_remove.get(chat_id):
        word = update.message.text
        cursor.execute("DELETE FROM filters WHERE chat_id=? AND word=?", (chat_id, word))
        conn.commit()
        await update.message.reply_text(f"Filter '{word}' removed.")
        waiting_filter_remove.pop(chat_id)

# ---------------- CAPTCHA ----------------
async def welcome_new_member(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    for user in update.message.new_chat_members:
        if user.is_bot:
            continue

        # restrict
        await chat.restrict_member(user.id, ChatPermissions(can_send_messages=False))

        # math captcha
        a,b=random.randint(1,9),random.randint(1,9)
        ans = a+b
        captcha_answers[user.id] = ans
        keyboard = [
            [InlineKeyboardButton(str(ans), callback_data=f"captcha_{user.id}_{ans}"),
             InlineKeyboardButton(str(ans+1), callback_data=f"captcha_{user.id}_{ans+1}")],
            [InlineKeyboardButton(str(ans-1), callback_data=f"captcha_{user.id}_{ans-1}"),
             InlineKeyboardButton(str(ans+2), callback_data=f"captcha_{user.id}_{ans+2}")]
        ]
        await update.message.reply_text(f"Welcome {user.first_name}, solve: {a}+{b}", reply_markup=InlineKeyboardMarkup(keyboard))

        cursor.execute("SELECT captcha_timeout FROM settings WHERE chat_id=?", (chat.id,))
        row = cursor.fetchone()
        timeout = row[0] if row else 60
        asyncio.create_task(captcha_timeout(chat,user.id,timeout))

async def captcha_timeout(chat,user_id,timeout):
    await asyncio.sleep(timeout)
    if user_id in captcha_answers:
        try:
            await chat.ban_member(user_id)
        except: pass
        captcha_answers.pop(user_id)

async def captcha_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    parts = query.data.split("_")
    uid, ans = int(parts[1]), int(parts[2])
    if query.from_user.id != uid:
        await query.answer("This CAPTCHA is not for you.", show_alert=True)
        return
    if captcha_answers.get(uid) == ans:
        await query.message.edit_text("Verification successful!")
        await query.message.chat.restrict_member(uid, ChatPermissions(
            can_send_messages=True, can_send_media_messages=True,
            can_send_other_messages=True
        ))
        captcha_answers.pop(uid)

# ---------------- INVITE / LEADERBOARD ----------------
async def invite(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    link = await chat.export_invite_link()
    await update.message.reply_text(f"Invite link: {link}")

async def lb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    cursor.execute("SELECT user_id, invites FROM leaderboard WHERE chat_id=? ORDER BY invites DESC LIMIT 10", (chat_id,))
    rows = cursor.fetchall()
    if not rows:
        await update.message.reply_text("No leaderboard yet.")
        return
    text = "🏆 Invite Leaderboard:\n"
    for i, (uid, inv) in enumerate(rows,1):
        text += f"{i}. {uid} - {inv}\n"
    await update.message.reply_text(text)

async def resetlb(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    cursor.execute("DELETE FROM leaderboard WHERE chat_id=?", (chat_id,))
    conn.commit()
    await update.message.reply_text("Leaderboard reset.")

# ---------------- TAG ALL ----------------
async def tagall(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    if chat_id not in chat_members:
        await update.message.reply_text("No members stored yet.")
        return
    mentions = ""
    for uid in chat_members[chat_id]:
        mentions += f"[user](tg://user?id={uid}) "
    await update.message.reply_text(mentions, parse_mode="Markdown")

# ---------------- MAIN ----------------
def main():
    app = ApplicationBuilder().token(TOKEN).build()
    # Commands
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("invite", invite))
    app.add_handler(CommandHandler(["lb","leaderboard"], lb))
    app.add_handler(CommandHandler("resetlb", resetlb))
    app.add_handler(CommandHandler("tagall", tagall))

    # Buttons
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_handler(CallbackQueryHandler(captcha_button, pattern="^captcha_"))

    # Messages
    app.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, welcome_new_member))
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, message_handler))

    # Run
    app.run_polling()

if __name__=="__main__":
    main()