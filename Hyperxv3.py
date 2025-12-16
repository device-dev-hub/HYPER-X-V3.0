import asyncio
import os
import json
import logging
import random
import time
import re
from typing import Dict, List, Set
from telegram import Update, Bot
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters, ConversationHandler
from telegram.error import TelegramError, RetryAfter, TimedOut, NetworkError, BadRequest, Forbidden
from telegram.constants import ChatType

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger("MultiBotController")

NC_BOT_ID, NC_CHAT_ID, NC_TARGET = range(3)
SPAM_BOT_ID, SPAM_CHAT_ID, SPAM_TARGET = range(3, 6)
STOPNC_BOT_ID, STOPNC_CHAT_ID = range(6, 8)
STOPSPAM_BOT_ID, STOPSPAM_CHAT_ID = range(8, 10)
SENDTO_BOT_ID, SENDTO_CHAT_ID, SENDTO_MESSAGE = range(10, 13)
ADDBOT_TOKEN = range(13, 14)
REMOVEBOT_ID = range(14, 15)
STARTBOT_ID = range(15, 16)
STOPBOT_ID = range(16, 17)
GRANT_USER_ID, GRANT_PERMISSION = range(17, 19)
REVOKE_USER_ID, REVOKE_PERMISSION = range(19, 21)
ADDUSER_ID = range(21, 22)
REMOVEUSER_ID = range(22, 23)
BROADCAST_MESSAGE = range(23, 24)
TARGET_CHAT_ID, TARGET_NAME = range(24, 26)

OWNER_ID = 5206554804
BOTS_FILE = "bots.json"
TEMPLATES_FILE = "templates.json"

BOT_LIMIT_NORMAL = 5
BOT_LIMIT_MESSAGE = "DEV HERE 🎀 Sir Ji Bot Limit Khtm Hua Or Bot Add Krne Ke Liye Paid 💰 Lijiye (@god_olds) Bieee cutuuu <3 👑🥀"

HEART_EMOJIS = ['❤️', '🧡', '💛', '💚', '💙', '💜', '🤎', '🖤', '🤍', '💘', '💝', '💖', '💗', '💓', '💞', '💌', '💕', '💟', '♥️', '❣️', '💔']

UNAUTHORIZED_MESSAGE = "𝐃𝐄𝐕 𝐏𝐀𝐏𝐀 𝐒𝐄 𝐁𝐈𝐊𝐇 𝐌𝐀𝐍𝐆 🤣🎀😻"

DEFAULT_NC_TEMPLATES = []

DEFAULT_SPAM_TEMPLATES = []

DEFAULT_REPLY_TEMPLATES = [
    "{target} ---RDI🐣",
    "{target} चुद गया!",
    "{target} Chuda",
    "{target} Ki Ma Randi",
    "{target} gareeb ka bachha",
]


def extract_retry_after(error_str):
    match = re.search(r'retry after (\d+)', error_str.lower())
    if match:
        return int(match.group(1))
    return None


COMMAND_LOCKS: Dict[int, asyncio.Lock] = {}


def get_command_lock(chat_id: int) -> asyncio.Lock:
    if chat_id not in COMMAND_LOCKS:
        COMMAND_LOCKS[chat_id] = asyncio.Lock()
    return COMMAND_LOCKS[chat_id]


class ManagedBotInstance:
    def __init__(self, bot_id: str, owner_id: int):
        self.bot_id = bot_id
        self.owner_id = owner_id
        self.authorized_users: Set[int] = set()
        self.active_spam_tasks: Dict[int, List[asyncio.Task]] = {}
        self.active_nc_tasks: Dict[int, List[asyncio.Task]] = {}
        self.active_custom_nc_tasks: Dict[int, List[asyncio.Task]] = {}
        self.active_reply_tasks: Dict[int, asyncio.Task] = {}
        self.active_reply_targets: Dict[int, str] = {}
        self.pending_replies: Dict[int, List[int]] = {}
        self.chat_delays: Dict[int, float] = {}
        self.chat_threads: Dict[int, int] = {}
        self.locks: Dict[int, asyncio.Lock] = {}
        self.stats = {"sent": 0, "errors": 0, "start_time": time.time()}

    def get_lock(self, chat_id: int) -> asyncio.Lock:
        if chat_id not in self.locks:
            self.locks[chat_id] = asyncio.Lock()
        return self.locks[chat_id]

    def is_authorized(self, user_id: int) -> bool:
        return user_id == self.owner_id or user_id == OWNER_ID or user_id in self.authorized_users

    async def safe_cancel_tasks(self, tasks: List[asyncio.Task]):
        for task in tasks:
            if not task.done():
                task.cancel()
        for task in tasks:
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=2.0)
            except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                pass

    async def stop_all_tasks(self) -> int:
        all_tasks = []
        for chat_id, tasks in list(self.active_spam_tasks.items()):
            all_tasks.extend(tasks)
        self.active_spam_tasks.clear()
        for chat_id, tasks in list(self.active_nc_tasks.items()):
            all_tasks.extend(tasks)
        self.active_nc_tasks.clear()
        for chat_id, tasks in list(self.active_custom_nc_tasks.items()):
            all_tasks.extend(tasks)
        self.active_custom_nc_tasks.clear()
        for chat_id, task in list(self.active_reply_tasks.items()):
            all_tasks.append(task)
        self.active_reply_tasks.clear()
        self.active_reply_targets.clear()
        self.pending_replies.clear()
        await self.safe_cancel_tasks(all_tasks)
        return len(all_tasks)


MANAGED_BOT_INSTANCES: Dict[str, ManagedBotInstance] = {}


class MultiBotController:
    def __init__(self):
        self.managed_bots: Dict[str, Application] = {}
        self.bot_info: Dict[str, dict] = {}
        self.authorized_users: Set[int] = {OWNER_ID}
        self.sudo_users: Set[int] = set()
        self.user_permissions: Dict[int, Set[str]] = {}
        self.user_nc_templates: Dict[int, List[str]] = {}
        self.user_spam_templates: Dict[int, List[str]] = {}
        self.user_reply_templates: Dict[int, List[str]] = {}
        self.active_nc_tasks: Dict[str, asyncio.Task] = {}
        self.active_spam_tasks: Dict[str, asyncio.Task] = {}
        self.active_target_tasks: Dict[str, asyncio.Task] = {}
        self.load_bots()
        self.load_templates()

    def get_nc_templates(self, user_id: int) -> List[str]:
        return self.user_nc_templates.get(user_id, [])

    def get_spam_templates(self, user_id: int) -> List[str]:
        return self.user_spam_templates.get(user_id, [])

    def get_reply_templates(self, user_id: int) -> List[str]:
        return self.user_reply_templates.get(user_id, DEFAULT_REPLY_TEMPLATES.copy())

    def load_bots(self):
        if os.path.exists(BOTS_FILE):
            try:
                with open(BOTS_FILE, 'r') as f:
                    data = json.load(f)
                    self.bot_info = data.get("bots", {})
                    self.authorized_users = set(data.get("authorized_users", [OWNER_ID]))
                    if OWNER_ID not in self.authorized_users:
                        self.authorized_users.add(OWNER_ID)
                    self.sudo_users = set(data.get("sudo_users", []))
                    perms = data.get("user_permissions", {})
                    self.user_permissions = {int(k): set(v) for k, v in perms.items()}
            except Exception as e:
                logger.error(f"Error loading bots: {e}")
                self.bot_info = {}

    def load_templates(self):
        if os.path.exists(TEMPLATES_FILE):
            try:
                with open(TEMPLATES_FILE, 'r') as f:
                    data = json.load(f)
                    nc_data = data.get("user_nc_templates", {})
                    self.user_nc_templates = {int(k): v for k, v in nc_data.items()}
                    spam_data = data.get("user_spam_templates", {})
                    self.user_spam_templates = {int(k): v for k, v in spam_data.items()}
                    reply_data = data.get("user_reply_templates", {})
                    self.user_reply_templates = {int(k): v for k, v in reply_data.items()}
            except Exception as e:
                logger.error(f"Error loading templates: {e}")

    def save_bots(self):
        try:
            data = {
                "bots": self.bot_info,
                "authorized_users": list(self.authorized_users),
                "sudo_users": list(self.sudo_users),
                "user_permissions": {str(k): list(v) for k, v in self.user_permissions.items()}
            }
            with open(BOTS_FILE, 'w') as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            logger.error(f"Error saving bots: {e}")

    def save_templates(self):
        try:
            data = {
                "user_nc_templates": {str(k): v for k, v in self.user_nc_templates.items()},
                "user_spam_templates": {str(k): v for k, v in self.user_spam_templates.items()},
                "user_reply_templates": {str(k): v for k, v in self.user_reply_templates.items()}
            }
            with open(TEMPLATES_FILE, 'w') as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            logger.error(f"Error saving templates: {e}")

    def is_authorized(self, user_id: int) -> bool:
        return user_id == OWNER_ID or user_id in self.authorized_users

    def is_owner(self, user_id: int) -> bool:
        return user_id == OWNER_ID

    def has_permission(self, user_id: int, permission: str) -> bool:
        if user_id == OWNER_ID:
            return True
        return permission in self.user_permissions.get(user_id, set())

    def grant_permission(self, user_id: int, permission: str):
        if user_id not in self.user_permissions:
            self.user_permissions[user_id] = set()
        self.user_permissions[user_id].add(permission)
        if user_id not in self.authorized_users:
            self.authorized_users.add(user_id)
        self.save_bots()

    def revoke_permission(self, user_id: int, permission: str):
        if user_id in self.user_permissions:
            self.user_permissions[user_id].discard(permission)
        self.save_bots()

    def get_user_permissions(self, user_id: int) -> Set[str]:
        if user_id == OWNER_ID:
            return {"all"}
        return self.user_permissions.get(user_id, set())

    def is_sudo(self, user_id: int) -> bool:
        return user_id in self.sudo_users

    def is_admin_or_sudo(self, user_id: int) -> bool:
        return user_id == OWNER_ID or user_id in self.sudo_users

    def get_user_bot_count(self, user_id: int) -> int:
        count = 0
        for bot_id, info in self.bot_info.items():
            if info.get("added_by") == user_id:
                count += 1
        return count

    def user_owns_bot(self, user_id: int, bot_id: str) -> bool:
        """Check if user owns the bot or is the main owner"""
        if user_id == OWNER_ID:
            return True
        if bot_id not in self.bot_info:
            return False
        return self.bot_info[bot_id].get("added_by") == user_id

    def get_user_bots(self, user_id: int) -> Dict[str, dict]:
        """Get all bots owned by a user (owner sees all)"""
        if user_id == OWNER_ID:
            return self.bot_info
        return {bid: info for bid, info in self.bot_info.items() if info.get("added_by") == user_id}

    def can_add_bot(self, user_id: int) -> bool:
        if self.is_admin_or_sudo(user_id):
            return True
        return self.get_user_bot_count(user_id) < BOT_LIMIT_NORMAL

    def add_sudo(self, user_id: int):
        self.sudo_users.add(user_id)
        if user_id not in self.authorized_users:
            self.authorized_users.add(user_id)
        self.save_bots()

    def remove_sudo(self, user_id: int):
        self.sudo_users.discard(user_id)
        self.save_bots()


controller = MultiBotController()

AVAILABLE_PERMISSIONS = ["start", "stop", "add", "remove", "broadcast", "nc", "spam", "target", "reply"]


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not controller.is_authorized(update.effective_user.id):
        await update.message.reply_text("You are not authorized to use this bot.")
        return

    help_text = """
╔══════════════════════════════════════════╗
║   ⚡ 𝐇𝐘𝐏𝐄𝐑-𝐗 𝐌𝐮𝐥𝐭𝐢-𝐁𝐨𝐭 𝐂𝐨𝐧𝐭𝐫𝐨𝐥𝐥𝐞𝐫 ⚡   ║
╚══════════════════════════════════════════╝

━━━━ 🤖 𝐁𝐎𝐓 𝐌𝐀𝐍𝐀𝐆𝐄𝐌𝐄𝐍𝐓 ━━━━
/addbot - Add a new bot (step-by-step)
/removebot - Remove a bot
/listbots - List all managed bots
/botinfo - Get bot details
/startbot - Start a bot
/stopbot - Stop a bot
/startall - Start all bots
/stopall - Stop all bots

━━━━ 🔥 𝐀𝐓𝐓𝐀𝐂𝐊 𝐂𝐎𝐌𝐌𝐀𝐍𝐃𝐒 ━━━━
/nc - Start Name Change loop
/stopnc - Stop NC loop
/spam - Start Spam loop
/stopspam - Stop Spam loop
/target - NC + Spam together on all bots

━━━━ 📝 𝐓𝐄𝐌𝐏𝐋𝐀𝐓𝐄𝐒 ━━━━
/addnc <template> - Add NC template
/listnc - List NC templates
/removenc <num/all> - Remove NC template
/addspam <template> - Add spam template
/listspam - List spam templates
/removespam <num/all> - Remove spam template

━━━━ 👥 𝐔𝐒𝐄𝐑 𝐌𝐀𝐍𝐀𝐆𝐄𝐌𝐄𝐍𝐓 ━━━━
/adduser - Authorize a user
/removeuser - Remove user access
/listusers - List authorized users
/addsudo - Add sudo user (Owner)
/removesudo - Remove sudo (Owner)
/listsudo - List sudo users

━━━━ 🔐 𝐏𝐄𝐑𝐌𝐈𝐒𝐒𝐈𝐎𝐍𝐒 ━━━━
/grant - Grant permission (Owner)
/revoke - Revoke permission (Owner)
/perms - View permissions
/powers - List available powers

━━━━ 📢 𝐁𝐑𝐎𝐀𝐃𝐂𝐀𝐒𝐓 ━━━━
/broadcast - Send to all chats
/sendto - Send to specific chat

━━━━ 📊 𝐒𝐓𝐀𝐓𝐔𝐒 ━━━━
/status - Controller status
/help - This message

⚡ 𝐂𝐡𝐢𝐥𝐝 𝐁𝐨𝐭 𝐏𝐨𝐰𝐞𝐫𝐬:
• Multi-threaded NC/Spam
• Custom NC with emojis
• Reply loops
• Delay/Thread settings
"""
    await update.message.reply_text(help_text)


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await start(update, context)


async def powers_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not controller.is_authorized(update.effective_user.id):
        await update.message.reply_text("Not authorized.")
        return

    text = """
🔐 **Available Permissions:**

• `start` - Start bots
• `stop` - Stop bots
• `add` - Add new bots
• `remove` - Remove bots
• `broadcast` - Send broadcasts
• `nc` - Use name change
• `spam` - Use spam
• `target` - Use target mode
• `reply` - Use reply mode

Use /grant to give powers.
"""
    await update.message.reply_text(text, parse_mode="Markdown")


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    await update.message.reply_text("❌ Operation cancelled. Type /help to see commands.")
    return ConversationHandler.END


async def add_bot_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not controller.is_authorized(user_id):
        await update.message.reply_text("Not authorized.")
        return ConversationHandler.END

    if not controller.has_permission(user_id, "add"):
        await update.message.reply_text("❌ You don't have permission to add bots.")
        return ConversationHandler.END

    if not controller.can_add_bot(user_id):
        await update.message.reply_text(BOT_LIMIT_MESSAGE)
        return ConversationHandler.END

    if context.args:
        context.user_data['token'] = context.args[0]
        return await add_bot_finish(update, context)

    await update.message.reply_text(
        "🤖 **Let's add a new bot!**\n\n"
        "📝 Please send me the bot token.\n"
        "_(Get it from @BotFather)_\n\n"
        "Type /cancel to stop.",
        parse_mode="Markdown"
    )
    return ADDBOT_TOKEN[0]


async def add_bot_finish(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    token = context.user_data.get('token') or update.message.text.strip()

    if not controller.can_add_bot(user_id):
        await update.message.reply_text(BOT_LIMIT_MESSAGE)
        context.user_data.clear()
        return ConversationHandler.END

    try:
        bot = Bot(token=token)
        bot_info = await bot.get_me()
        bot_id = str(bot_info.id)

        if bot_id in controller.bot_info:
            await update.message.reply_text(f"⚠️ Bot @{bot_info.username} is already added!")
            context.user_data.clear()
            return ConversationHandler.END

        controller.bot_info[bot_id] = {
            "token": token,
            "username": bot_info.username,
            "first_name": bot_info.first_name,
            "status": "stopped",
            "chats": [],
            "added_by": user_id
        }
        controller.save_bots()

        await update.message.reply_text(
            f"✅ **Bot added successfully!**\n\n"
            f"🆔 ID: `{bot_id}`\n"
            f"👤 Username: @{bot_info.username}\n"
            f"📛 Name: {bot_info.first_name}\n"
            f"📊 Status: Stopped\n\n"
            f"Use /startbot to start it!",
            parse_mode="Markdown"
        )

    except TelegramError as e:
        await update.message.reply_text(f"❌ Failed to add bot: {e}\nPlease check the token.")
    except Exception as e:
        await update.message.reply_text(f"❌ Error: {e}")

    context.user_data.clear()
    return ConversationHandler.END


async def remove_bot_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not controller.is_authorized(user_id):
        await update.message.reply_text("Not authorized.")
        return ConversationHandler.END

    if not controller.has_permission(user_id, "remove"):
        await update.message.reply_text("❌ You don't have permission to remove bots.")
        return ConversationHandler.END

    if context.args:
        context.user_data['bot_id'] = context.args[0]
        return await remove_bot_finish(update, context)

    user_bots = controller.get_user_bots(user_id)
    if not user_bots:
        await update.message.reply_text("📭 No bots added yet. Use /addbot first.")
        return ConversationHandler.END

    bot_list = "🗑️ **Select bot to remove:**\n\n"
    for bid, info in user_bots.items():
        status = "🟢" if info.get('status') == 'running' else "🔴"
        bot_list += f"{status} `{bid}` - @{info.get('username', 'Unknown')}\n"

    await update.message.reply_text(
        f"{bot_list}\n"
        "📝 Send me the Bot ID to remove.\n\n"
        "Type /cancel to stop.",
        parse_mode="Markdown"
    )
    return REMOVEBOT_ID[0]


async def remove_bot_finish(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    bot_id = context.user_data.get('bot_id') or update.message.text.strip()

    if bot_id not in controller.bot_info:
        await update.message.reply_text(f"❌ Bot ID `{bot_id}` not found.", parse_mode="Markdown")
        context.user_data.clear()
        return ConversationHandler.END

    if not controller.user_owns_bot(user_id, bot_id):
        await update.message.reply_text("❌ You don't have access to this bot.")
        context.user_data.clear()
        return ConversationHandler.END

    if bot_id in controller.managed_bots:
        try:
            app = controller.managed_bots[bot_id]
            await app.updater.stop()
            await app.stop()
            await app.shutdown()
            del controller.managed_bots[bot_id]
        except Exception as e:
            logger.error(f"Error stopping bot: {e}")

    if bot_id in MANAGED_BOT_INSTANCES:
        await MANAGED_BOT_INSTANCES[bot_id].stop_all_tasks()
        del MANAGED_BOT_INSTANCES[bot_id]

    username = controller.bot_info[bot_id].get("username", "Unknown")
    del controller.bot_info[bot_id]
    controller.save_bots()

    await update.message.reply_text(f"✅ Bot @{username} removed successfully!")
    context.user_data.clear()
    return ConversationHandler.END


async def list_bots(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not controller.is_authorized(user_id):
        await update.message.reply_text("Not authorized.")
        return

    user_bots = controller.get_user_bots(user_id)
    if not user_bots:
        await update.message.reply_text("📭 No bots added yet. Use /addbot to add one.")
        return

    text = "🤖 **Your Managed Bots:**\n\n"
    for bot_id, info in user_bots.items():
        status = "🟢 Running" if info.get('status') == 'running' else "🔴 Stopped"
        text += f"**@{info.get('username', 'Unknown')}**\n"
        text += f"   ID: `{bot_id}`\n"
        text += f"   Status: {status}\n\n"

    await update.message.reply_text(text, parse_mode="Markdown")


async def bot_info_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not controller.is_authorized(user_id):
        await update.message.reply_text("Not authorized.")
        return

    if not context.args:
        await update.message.reply_text("Usage: /botinfo <bot_id>")
        return

    bot_id = context.args[0]
    if bot_id not in controller.bot_info:
        await update.message.reply_text(f"❌ Bot ID `{bot_id}` not found.", parse_mode="Markdown")
        return

    if not controller.user_owns_bot(user_id, bot_id):
        await update.message.reply_text("❌ You don't have access to this bot.")
        return

    info = controller.bot_info[bot_id]
    status = "🟢 Running" if info.get('status') == 'running' else "🔴 Stopped"

    text = f"""
📊 **Bot Information:**

🆔 ID: `{bot_id}`
👤 Username: @{info.get('username', 'Unknown')}
📛 Name: {info.get('first_name', 'Unknown')}
📊 Status: {status}
👤 Added by: {info.get('added_by', 'Unknown')}
"""
    await update.message.reply_text(text, parse_mode="Markdown")


async def nc_loop(bot: Bot, chat_id: int, target: str, templates: List[str], instance: ManagedBotInstance):
    msg_index = 0
    while True:
        try:
            delay = instance.chat_delays.get(chat_id, 0)
            template = templates[msg_index % len(templates)]
            display_name = template.format(target=target)

            try:
                await bot.set_chat_title(chat_id, display_name[:128])
                instance.stats["sent"] += 1
            except RetryAfter as e:
                await asyncio.sleep(e.retry_after + 1)
            except (BadRequest, Forbidden):
                break
            except Exception:
                instance.stats["errors"] += 1

            msg_index += 1
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            break
        except Exception:
            await asyncio.sleep(1)


async def spam_loop(bot: Bot, chat_id: int, target: str, templates: List[str], instance: ManagedBotInstance):
    msg_index = 0
    while True:
        try:
            delay = instance.chat_delays.get(chat_id, 0)
            template = templates[msg_index % len(templates)]
            message = template.format(target=target)

            try:
                await bot.send_message(chat_id, message)
                instance.stats["sent"] += 1
            except RetryAfter as e:
                await asyncio.sleep(e.retry_after + 1)
            except (BadRequest, Forbidden):
                break
            except Exception:
                instance.stats["errors"] += 1

            msg_index += 1
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            break
        except Exception:
            await asyncio.sleep(1)


async def custom_nc_loop(bot: Bot, chat_id: int, custom_name: str, instance: ManagedBotInstance):
    while True:
        try:
            delay = instance.chat_delays.get(chat_id, 0)
            emoji = random.choice(HEART_EMOJIS)
            display_name = f"{custom_name} {emoji}"

            try:
                await bot.set_chat_title(chat_id, display_name[:128])
                instance.stats["sent"] += 1
            except RetryAfter as e:
                await asyncio.sleep(e.retry_after + 1)
            except (BadRequest, Forbidden):
                break
            except Exception:
                instance.stats["errors"] += 1

            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            break
        except Exception:
            await asyncio.sleep(1)


async def reply_loop(bot: Bot, chat_id: int, target: str, templates: List[str], instance: ManagedBotInstance):
    while True:
        try:
            if chat_id in instance.pending_replies and instance.pending_replies[chat_id]:
                msg_id = instance.pending_replies[chat_id].pop(0)
                template = random.choice(templates)
                message = template.format(target=target)

                try:
                    await bot.send_message(chat_id, message, reply_to_message_id=msg_id)
                    instance.stats["sent"] += 1
                except Exception:
                    instance.stats["errors"] += 1

            await asyncio.sleep(0.5)
        except asyncio.CancelledError:
            break
        except Exception:
            await asyncio.sleep(1)


def build_child_bot_handlers(bot_id: str):
    instance = MANAGED_BOT_INSTANCES.get(bot_id)
    if not instance:
        instance = ManagedBotInstance(bot_id, OWNER_ID)
        MANAGED_BOT_INSTANCES[bot_id] = instance

    async def child_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not instance.is_authorized(update.effective_user.id):
            await update.message.reply_text(UNAUTHORIZED_MESSAGE)
            return

        help_text = f"""
𓆩 𝐁𝐎𝐓 {bot_id} 𓆪 - ⚡ 𝐇𝐘𝐏𝐄𝐑-𝐗 𝐯𝟑.𝟎 ⚡

━━━━ 𝐀𝐓𝐓𝐀𝐂𝐊 𝐂𝐎𝐌𝐌𝐀𝐍𝐃𝐒 ━━━━
/target <name> - NC + SPAM together!
/nc <name> - Name change LOOP
/ctmnc <name> - Custom NC + emoji LOOP
/spam <target> - Spam LOOP
/reply <target> - Reply to messages LOOP

━━━━ 𝐂𝐎𝐍𝐓𝐑𝐎𝐋 ━━━━
/delay <seconds> - Set delay (default: 0)
/threads <1-50> - Set thread count

━━━━ 𝐒𝐓𝐎𝐏 ━━━━
/stopnc - Stop NC loop
/stopctmnc - Stop custom NC loop
/stopspam - Stop spam loop
/stopreply - Stop reply loop
/stopall - Stop ALL loops

━━━━ 𝐒𝐔𝐃𝐎 ━━━━
/sudo <id> - Add authorized user
/unsudo <id> - Remove authorized user
/sudolist - List authorized users

━━━━ 𝐔𝐓𝐈𝐋𝐈𝐓𝐘 ━━━━
/ping - Bot latency
/status - Live statistics
"""
        await update.message.reply_text(help_text)

    async def child_nc(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not instance.is_authorized(update.effective_user.id):
            await update.message.reply_text(UNAUTHORIZED_MESSAGE)
            return

        chat = update.effective_chat
        if chat.type not in [ChatType.GROUP, ChatType.SUPERGROUP]:
            await update.message.reply_text("⚠️ This command only works in groups!")
            return

        if not context.args:
            await update.message.reply_text("Usage: /nc <name>")
            return

        target = " ".join(context.args)
        chat_id = chat.id
        bot = context.bot
        user_id = update.effective_user.id

        user_templates = controller.get_nc_templates(user_id)
        if not user_templates:
            await update.message.reply_text("📭 You have no NC templates. Add some using /addnc in the controller bot.")
            return

        async with get_command_lock(chat_id):
            if chat_id in instance.active_nc_tasks:
                await instance.safe_cancel_tasks(instance.active_nc_tasks[chat_id])

            num_threads = instance.chat_threads.get(chat_id, 1)
            tasks = []
            for i in range(num_threads):
                task = asyncio.create_task(nc_loop(bot, chat_id, target, user_templates, instance))
                tasks.append(task)
            instance.active_nc_tasks[chat_id] = tasks

        await update.message.reply_text(f"🔥 NC LOOP started with {num_threads} threads!")

    async def child_stop_nc(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not instance.is_authorized(update.effective_user.id):
            await update.message.reply_text(UNAUTHORIZED_MESSAGE)
            return

        chat_id = update.effective_chat.id
        async with get_command_lock(chat_id):
            if chat_id in instance.active_nc_tasks:
                await instance.safe_cancel_tasks(instance.active_nc_tasks[chat_id])
                del instance.active_nc_tasks[chat_id]
                await update.message.reply_text("✅ NC LOOP stopped!")
            else:
                await update.message.reply_text("⚠️ No active NC loop!")

    async def child_ctmnc(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not instance.is_authorized(update.effective_user.id):
            await update.message.reply_text(UNAUTHORIZED_MESSAGE)
            return

        chat = update.effective_chat
        if chat.type not in [ChatType.GROUP, ChatType.SUPERGROUP]:
            await update.message.reply_text("⚠️ This command only works in groups!")
            return

        if not context.args:
            await update.message.reply_text("Usage: /ctmnc <custom name>")
            return

        custom_name = " ".join(context.args)
        chat_id = chat.id
        bot = context.bot

        async with get_command_lock(chat_id):
            if chat_id in instance.active_custom_nc_tasks:
                await instance.safe_cancel_tasks(instance.active_custom_nc_tasks[chat_id])

            num_threads = instance.chat_threads.get(chat_id, 1)
            tasks = []
            for i in range(num_threads):
                task = asyncio.create_task(custom_nc_loop(bot, chat_id, custom_name, instance))
                tasks.append(task)
            instance.active_custom_nc_tasks[chat_id] = tasks

        await update.message.reply_text(f"💖 Custom NC LOOP started with {num_threads} threads!")

    async def child_stop_ctmnc(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not instance.is_authorized(update.effective_user.id):
            await update.message.reply_text(UNAUTHORIZED_MESSAGE)
            return

        chat_id = update.effective_chat.id
        async with get_command_lock(chat_id):
            if chat_id in instance.active_custom_nc_tasks:
                await instance.safe_cancel_tasks(instance.active_custom_nc_tasks[chat_id])
                del instance.active_custom_nc_tasks[chat_id]
                await update.message.reply_text("✅ Custom NC LOOP stopped!")
            else:
                await update.message.reply_text("⚠️ No active custom NC loop!")

    async def child_spam(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not instance.is_authorized(update.effective_user.id):
            await update.message.reply_text(UNAUTHORIZED_MESSAGE)
            return

        chat = update.effective_chat
        if chat.type not in [ChatType.GROUP, ChatType.SUPERGROUP]:
            await update.message.reply_text("⚠️ This command only works in groups!")
            return

        if not context.args:
            await update.message.reply_text("Usage: /spam <target>")
            return

        target = " ".join(context.args)
        chat_id = chat.id
        bot = context.bot
        user_id = update.effective_user.id

        user_templates = controller.get_spam_templates(user_id)
        if not user_templates:
            await update.message.reply_text("📭 You have no Spam templates. Add some using /addspam in the controller bot.")
            return

        async with get_command_lock(chat_id):
            if chat_id in instance.active_spam_tasks:
                await instance.safe_cancel_tasks(instance.active_spam_tasks[chat_id])

            num_threads = instance.chat_threads.get(chat_id, 1)
            tasks = []
            for i in range(num_threads):
                task = asyncio.create_task(spam_loop(bot, chat_id, target, user_templates, instance))
                tasks.append(task)
            instance.active_spam_tasks[chat_id] = tasks

        await update.message.reply_text(f"🔥 SPAM LOOP started with {num_threads} threads!")

    async def child_stop_spam(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not instance.is_authorized(update.effective_user.id):
            await update.message.reply_text(UNAUTHORIZED_MESSAGE)
            return

        chat_id = update.effective_chat.id
        async with get_command_lock(chat_id):
            if chat_id in instance.active_spam_tasks:
                await instance.safe_cancel_tasks(instance.active_spam_tasks[chat_id])
                del instance.active_spam_tasks[chat_id]
                await update.message.reply_text("✅ SPAM LOOP stopped!")
            else:
                await update.message.reply_text("⚠️ No active spam loop!")

    async def child_reply(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not instance.is_authorized(update.effective_user.id):
            await update.message.reply_text(UNAUTHORIZED_MESSAGE)
            return

        chat = update.effective_chat
        if chat.type not in [ChatType.GROUP, ChatType.SUPERGROUP]:
            await update.message.reply_text("⚠️ This command only works in groups!")
            return

        if not context.args:
            await update.message.reply_text("Usage: /reply <target>")
            return

        target = " ".join(context.args)
        chat_id = chat.id
        bot = context.bot
        user_id = update.effective_user.id

        user_templates = controller.get_reply_templates(user_id)

        async with get_command_lock(chat_id):
            if chat_id in instance.active_reply_tasks:
                instance.active_reply_tasks[chat_id].cancel()

            instance.active_reply_targets[chat_id] = target
            instance.pending_replies[chat_id] = []
            task = asyncio.create_task(reply_loop(bot, chat_id, target, user_templates, instance))
            instance.active_reply_tasks[chat_id] = task

        await update.message.reply_text(f"💬 Reply LOOP started for {target}!")

    async def child_stop_reply(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not instance.is_authorized(update.effective_user.id):
            await update.message.reply_text(UNAUTHORIZED_MESSAGE)
            return

        chat_id = update.effective_chat.id
        async with get_command_lock(chat_id):
            if chat_id in instance.active_reply_tasks:
                instance.active_reply_tasks[chat_id].cancel()
                del instance.active_reply_tasks[chat_id]
                if chat_id in instance.active_reply_targets:
                    del instance.active_reply_targets[chat_id]
                if chat_id in instance.pending_replies:
                    del instance.pending_replies[chat_id]
                await update.message.reply_text("✅ Reply LOOP stopped!")
            else:
                await update.message.reply_text("⚠️ No active reply loop!")

    async def child_target(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not instance.is_authorized(update.effective_user.id):
            await update.message.reply_text(UNAUTHORIZED_MESSAGE)
            return

        chat = update.effective_chat
        if chat.type not in [ChatType.GROUP, ChatType.SUPERGROUP]:
            await update.message.reply_text("⚠️ This command only works in groups!")
            return

        if not context.args:
            await update.message.reply_text("Usage: /target <name>")
            return

        target = " ".join(context.args)
        chat_id = chat.id
        bot = context.bot
        user_id = update.effective_user.id
        num_threads = instance.chat_threads.get(chat_id, 1)

        user_nc_templates = controller.get_nc_templates(user_id)
        user_spam_templates = controller.get_spam_templates(user_id)

        if not user_nc_templates and not user_spam_templates:
            await update.message.reply_text("📭 You have no templates. Add NC/Spam templates using /addnc or /addspam in the controller bot.")
            return

        async with get_command_lock(chat_id):
            if chat_id in instance.active_nc_tasks:
                await instance.safe_cancel_tasks(instance.active_nc_tasks[chat_id])
            if chat_id in instance.active_spam_tasks:
                await instance.safe_cancel_tasks(instance.active_spam_tasks[chat_id])

            nc_tasks = []
            spam_tasks = []
            for i in range(num_threads):
                if user_nc_templates:
                    nc_task = asyncio.create_task(nc_loop(bot, chat_id, target, user_nc_templates, instance))
                    nc_tasks.append(nc_task)
                if user_spam_templates:
                    spam_task = asyncio.create_task(spam_loop(bot, chat_id, target, user_spam_templates, instance))
                    spam_tasks.append(spam_task)

            instance.active_nc_tasks[chat_id] = nc_tasks
            instance.active_spam_tasks[chat_id] = spam_tasks

        running_modes = []
        if user_nc_templates:
            running_modes.append("NC")
        if user_spam_templates:
            running_modes.append("SPAM")
        await update.message.reply_text(f"🎯 TARGET MODE started with {num_threads} threads!\n{' + '.join(running_modes)} running on {target}!")

    async def child_delay(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not instance.is_authorized(update.effective_user.id):
            await update.message.reply_text(UNAUTHORIZED_MESSAGE)
            return

        if not context.args:
            await update.message.reply_text("Usage: /delay <seconds>")
            return

        try:
            delay = float(context.args[0])
            chat_id = update.effective_chat.id
            instance.chat_delays[chat_id] = delay
            await update.message.reply_text(f"⏱️ Delay set to {delay}s!")
        except ValueError:
            await update.message.reply_text("❌ Invalid delay value!")

    async def child_threads(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not instance.is_authorized(update.effective_user.id):
            await update.message.reply_text(UNAUTHORIZED_MESSAGE)
            return

        if not context.args:
            await update.message.reply_text("Usage: /threads <1-50>")
            return

        try:
            threads = int(context.args[0])
            if threads < 1 or threads > 50:
                await update.message.reply_text("⚠️ Threads must be 1-50!")
                return
            chat_id = update.effective_chat.id
            instance.chat_threads[chat_id] = threads
            await update.message.reply_text(f"🧵 Threads set to {threads}!")
        except ValueError:
            await update.message.reply_text("❌ Invalid thread count!")

    async def child_stopall(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not instance.is_authorized(update.effective_user.id):
            await update.message.reply_text(UNAUTHORIZED_MESSAGE)
            return

        count = await instance.stop_all_tasks()
        await update.message.reply_text(f"✅ Stopped {count} active tasks!")

    async def child_sudo(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if update.effective_user.id != OWNER_ID and update.effective_user.id != instance.owner_id:
            await update.message.reply_text("⛔ Only owner can use this!")
            return

        if not context.args:
            await update.message.reply_text("Usage: /sudo <user_id>")
            return

        try:
            user_id = int(context.args[0])
            instance.authorized_users.add(user_id)
            await update.message.reply_text(f"✅ User {user_id} added!")
        except ValueError:
            await update.message.reply_text("❌ Invalid user ID!")

    async def child_unsudo(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if update.effective_user.id != OWNER_ID and update.effective_user.id != instance.owner_id:
            await update.message.reply_text("⛔ Only owner can use this!")
            return

        if not context.args:
            await update.message.reply_text("Usage: /unsudo <user_id>")
            return

        try:
            user_id = int(context.args[0])
            instance.authorized_users.discard(user_id)
            await update.message.reply_text(f"✅ User {user_id} removed!")
        except ValueError:
            await update.message.reply_text("❌ Invalid user ID!")

    async def child_sudolist(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not instance.is_authorized(update.effective_user.id):
            await update.message.reply_text(UNAUTHORIZED_MESSAGE)
            return

        if not instance.authorized_users:
            await update.message.reply_text("📭 No authorized users.")
            return

        text = "👥 **Authorized Users:**\n\n"
        for uid in instance.authorized_users:
            text += f"• `{uid}`\n"
        await update.message.reply_text(text, parse_mode="Markdown")

    async def child_ping(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not instance.is_authorized(update.effective_user.id):
            await update.message.reply_text(UNAUTHORIZED_MESSAGE)
            return

        start = time.time()
        msg = await update.message.reply_text("🏓 Pong!")
        end = time.time()
        await msg.edit_text(f"🏓 Pong! `{int((end - start) * 1000)}ms`", parse_mode="Markdown")

    async def child_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not instance.is_authorized(update.effective_user.id):
            await update.message.reply_text(UNAUTHORIZED_MESSAGE)
            return

        uptime = time.time() - instance.stats["start_time"]
        hours, remainder = divmod(int(uptime), 3600)
        minutes, seconds = divmod(remainder, 60)

        text = f"""
📊 **Bot Status:**

✅ Messages Sent: {instance.stats['sent']}
❌ Errors: {instance.stats['errors']}
⏱️ Uptime: {hours}h {minutes}m {seconds}s
🔥 Active NC: {len(instance.active_nc_tasks)}
💬 Active Spam: {len(instance.active_spam_tasks)}
📝 Active Reply: {len(instance.active_reply_tasks)}
"""
        await update.message.reply_text(text, parse_mode="Markdown")

    async def message_collector(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not update.message:
            return
        chat_id = update.effective_chat.id
        if chat_id in instance.active_reply_targets:
            msg_id = update.message.message_id
            if chat_id not in instance.pending_replies:
                instance.pending_replies[chat_id] = []
            instance.pending_replies[chat_id].append(msg_id)

    return {
        "start": child_start,
        "help": child_start,
        "nc": child_nc,
        "stopnc": child_stop_nc,
        "ctmnc": child_ctmnc,
        "stopctmnc": child_stop_ctmnc,
        "spam": child_spam,
        "stopspam": child_stop_spam,
        "reply": child_reply,
        "stopreply": child_stop_reply,
        "target": child_target,
        "delay": child_delay,
        "threads": child_threads,
        "stopall": child_stopall,
        "sudo": child_sudo,
        "unsudo": child_unsudo,
        "sudolist": child_sudolist,
        "ping": child_ping,
        "status": child_status,
        "message_collector": message_collector,
    }


async def start_bot_cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not controller.is_authorized(user_id):
        await update.message.reply_text("Not authorized.")
        return ConversationHandler.END

    if not controller.has_permission(user_id, "start"):
        await update.message.reply_text("❌ You don't have permission to start bots.")
        return ConversationHandler.END

    if context.args:
        context.user_data['bot_id'] = context.args[0]
        return await start_bot_finish(update, context)

    user_bots = controller.get_user_bots(user_id)
    if not user_bots:
        await update.message.reply_text("📭 No bots added yet.")
        return ConversationHandler.END

    bot_list = "🚀 **Select bot to start:**\n\n"
    for bid, info in user_bots.items():
        status = "🟢" if info.get('status') == 'running' else "🔴"
        bot_list += f"{status} `{bid}` - @{info.get('username', 'Unknown')}\n"

    await update.message.reply_text(
        f"{bot_list}\n📝 Send me the Bot ID.\n\nType /cancel to stop.",
        parse_mode="Markdown"
    )
    return STARTBOT_ID[0]


async def start_bot_finish(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    bot_id = context.user_data.get('bot_id') or update.message.text.strip()

    if bot_id not in controller.bot_info:
        await update.message.reply_text(f"❌ Bot ID `{bot_id}` not found.", parse_mode="Markdown")
        context.user_data.clear()
        return ConversationHandler.END

    if not controller.user_owns_bot(user_id, bot_id):
        await update.message.reply_text("❌ You don't have access to this bot.")
        context.user_data.clear()
        return ConversationHandler.END

    if bot_id in controller.managed_bots:
        await update.message.reply_text(f"⚠️ Bot is already running!")
        context.user_data.clear()
        return ConversationHandler.END

    token = controller.bot_info[bot_id]["token"]

    try:
        app = Application.builder().token(token).build()
        handlers = build_child_bot_handlers(bot_id)

        app.add_handler(CommandHandler("start", handlers["start"]))
        app.add_handler(CommandHandler("help", handlers["help"]))
        app.add_handler(CommandHandler("nc", handlers["nc"]))
        app.add_handler(CommandHandler("stopnc", handlers["stopnc"]))
        app.add_handler(CommandHandler("ctmnc", handlers["ctmnc"]))
        app.add_handler(CommandHandler("stopctmnc", handlers["stopctmnc"]))
        app.add_handler(CommandHandler("spam", handlers["spam"]))
        app.add_handler(CommandHandler("stopspam", handlers["stopspam"]))
        app.add_handler(CommandHandler("reply", handlers["reply"]))
        app.add_handler(CommandHandler("stopreply", handlers["stopreply"]))
        app.add_handler(CommandHandler("target", handlers["target"]))
        app.add_handler(CommandHandler("delay", handlers["delay"]))
        app.add_handler(CommandHandler("threads", handlers["threads"]))
        app.add_handler(CommandHandler("stopall", handlers["stopall"]))
        app.add_handler(CommandHandler("sudo", handlers["sudo"]))
        app.add_handler(CommandHandler("unsudo", handlers["unsudo"]))
        app.add_handler(CommandHandler("sudolist", handlers["sudolist"]))
        app.add_handler(CommandHandler("ping", handlers["ping"]))
        app.add_handler(CommandHandler("status", handlers["status"]))
        app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, handlers["message_collector"]))

        await app.initialize()
        await app.start()
        await app.updater.start_polling(drop_pending_updates=True)

        controller.managed_bots[bot_id] = app
        controller.bot_info[bot_id]["status"] = "running"
        controller.save_bots()

        username = controller.bot_info[bot_id].get("username", "Unknown")
        await update.message.reply_text(f"✅ Bot @{username} started!\n\n🔥 HYPER powers enabled!")

    except Exception as e:
        await update.message.reply_text(f"❌ Failed to start bot: {e}")

    context.user_data.clear()
    return ConversationHandler.END


async def stop_bot_cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not controller.is_authorized(user_id):
        await update.message.reply_text("Not authorized.")
        return ConversationHandler.END

    if not controller.has_permission(user_id, "stop"):
        await update.message.reply_text("❌ You don't have permission to stop bots.")
        return ConversationHandler.END

    if context.args:
        context.user_data['bot_id'] = context.args[0]
        return await stop_bot_finish(update, context)

    user_bots = controller.get_user_bots(user_id)
    running_bots = {bid: info for bid, info in user_bots.items() if info.get('status') == 'running'}
    if not running_bots:
        await update.message.reply_text("📭 No running bots.")
        return ConversationHandler.END

    bot_list = "🛑 **Select bot to stop:**\n\n"
    for bid, info in running_bots.items():
        bot_list += f"🟢 `{bid}` - @{info.get('username', 'Unknown')}\n"

    await update.message.reply_text(
        f"{bot_list}\n📝 Send me the Bot ID.\n\nType /cancel to stop.",
        parse_mode="Markdown"
    )
    return STOPBOT_ID[0]


async def stop_bot_finish(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    bot_id = context.user_data.get('bot_id') or update.message.text.strip()

    if bot_id not in controller.bot_info:
        await update.message.reply_text(f"❌ Bot ID `{bot_id}` not found.", parse_mode="Markdown")
        context.user_data.clear()
        return ConversationHandler.END

    if not controller.user_owns_bot(user_id, bot_id):
        await update.message.reply_text("❌ You don't have access to this bot.")
        context.user_data.clear()
        return ConversationHandler.END

    if bot_id not in controller.managed_bots:
        await update.message.reply_text(f"⚠️ Bot is not running!")
        context.user_data.clear()
        return ConversationHandler.END

    try:
        if bot_id in MANAGED_BOT_INSTANCES:
            await MANAGED_BOT_INSTANCES[bot_id].stop_all_tasks()

        app = controller.managed_bots[bot_id]
        await app.updater.stop()
        await app.stop()
        await app.shutdown()

        del controller.managed_bots[bot_id]
        controller.bot_info[bot_id]["status"] = "stopped"
        controller.save_bots()

        username = controller.bot_info[bot_id].get("username", "Unknown")
        await update.message.reply_text(f"✅ Bot @{username} stopped!")

    except Exception as e:
        await update.message.reply_text(f"❌ Error stopping bot: {e}")

    context.user_data.clear()
    return ConversationHandler.END


async def start_all(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not controller.is_authorized(user_id):
        await update.message.reply_text("Not authorized.")
        return

    if not controller.has_permission(user_id, "start"):
        await update.message.reply_text("❌ No permission.")
        return

    user_bots = controller.get_user_bots(user_id)
    stopped_bots = {bid: info for bid, info in user_bots.items() if info.get('status') != 'running'}
    if not stopped_bots:
        await update.message.reply_text("✅ All your bots already running!")
        return

    await update.message.reply_text(f"🚀 Starting {len(stopped_bots)} bots...")

    started = 0
    for bot_id, info in stopped_bots.items():
        try:
            token = info["token"]
            app = Application.builder().token(token).build()
            handlers = build_child_bot_handlers(bot_id)

            app.add_handler(CommandHandler("start", handlers["start"]))
            app.add_handler(CommandHandler("help", handlers["help"]))
            app.add_handler(CommandHandler("nc", handlers["nc"]))
            app.add_handler(CommandHandler("stopnc", handlers["stopnc"]))
            app.add_handler(CommandHandler("ctmnc", handlers["ctmnc"]))
            app.add_handler(CommandHandler("stopctmnc", handlers["stopctmnc"]))
            app.add_handler(CommandHandler("spam", handlers["spam"]))
            app.add_handler(CommandHandler("stopspam", handlers["stopspam"]))
            app.add_handler(CommandHandler("reply", handlers["reply"]))
            app.add_handler(CommandHandler("stopreply", handlers["stopreply"]))
            app.add_handler(CommandHandler("target", handlers["target"]))
            app.add_handler(CommandHandler("delay", handlers["delay"]))
            app.add_handler(CommandHandler("threads", handlers["threads"]))
            app.add_handler(CommandHandler("stopall", handlers["stopall"]))
            app.add_handler(CommandHandler("sudo", handlers["sudo"]))
            app.add_handler(CommandHandler("unsudo", handlers["unsudo"]))
            app.add_handler(CommandHandler("sudolist", handlers["sudolist"]))
            app.add_handler(CommandHandler("ping", handlers["ping"]))
            app.add_handler(CommandHandler("status", handlers["status"]))
            app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, handlers["message_collector"]))

            await app.initialize()
            await app.start()
            await app.updater.start_polling(drop_pending_updates=True)

            controller.managed_bots[bot_id] = app
            controller.bot_info[bot_id]["status"] = "running"
            started += 1
            await asyncio.sleep(0.5)
        except Exception as e:
            logger.error(f"Failed to start bot {bot_id}: {e}")

    controller.save_bots()
    await update.message.reply_text(f"✅ Started {started}/{len(stopped_bots)} bots!")


async def stop_all(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not controller.is_authorized(user_id):
        await update.message.reply_text("Not authorized.")
        return

    if not controller.has_permission(user_id, "stop"):
        await update.message.reply_text("❌ No permission.")
        return

    user_bots = controller.get_user_bots(user_id)
    user_running_bots = [bid for bid in controller.managed_bots.keys() if bid in user_bots]
    if not user_running_bots:
        await update.message.reply_text("📭 No running bots.")
        return

    await update.message.reply_text(f"🛑 Stopping {len(user_running_bots)} bots...")

    stopped = 0
    for bot_id in user_running_bots:
        try:
            if bot_id in MANAGED_BOT_INSTANCES:
                await MANAGED_BOT_INSTANCES[bot_id].stop_all_tasks()

            app = controller.managed_bots[bot_id]
            await app.updater.stop()
            await app.stop()
            await app.shutdown()

            del controller.managed_bots[bot_id]
            controller.bot_info[bot_id]["status"] = "stopped"
            stopped += 1
        except Exception as e:
            logger.error(f"Error stopping bot {bot_id}: {e}")

    controller.save_bots()
    await update.message.reply_text(f"✅ Stopped {stopped} bots!")


async def status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not controller.is_authorized(user_id):
        await update.message.reply_text("Not authorized.")
        return

    user_bots = controller.get_user_bots(user_id)
    total = len(user_bots)
    running = len([bid for bid in controller.managed_bots.keys() if bid in user_bots])
    stopped = total - running

    text = f"""
📊 **Your Bot Status:**

🤖 Your Bots: {total}
🟢 Running: {running}
🔴 Stopped: {stopped}
"""
    if controller.is_owner(user_id):
        text += f"👥 Authorized Users: {len(controller.authorized_users)}\n"
        text += f"⭐ Sudo Users: {len(controller.sudo_users)}\n"
    await update.message.reply_text(text, parse_mode="Markdown")


async def add_user_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not controller.is_owner(update.effective_user.id):
        await update.message.reply_text("⛔ Only owner can add users.")
        return ConversationHandler.END

    if context.args:
        context.user_data['user_id'] = context.args[0]
        return await add_user_finish(update, context)

    await update.message.reply_text(
        "👥 **Add User**\n\n"
        "📝 Send me the User ID to authorize.\n\n"
        "Type /cancel to stop.",
        parse_mode="Markdown"
    )
    return ADDUSER_ID[0]


async def add_user_finish(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id_str = context.user_data.get('user_id') or update.message.text.strip()

    try:
        user_id = int(user_id_str)
        controller.authorized_users.add(user_id)
        controller.save_bots()
        await update.message.reply_text(f"✅ User `{user_id}` authorized!", parse_mode="Markdown")
    except ValueError:
        await update.message.reply_text("❌ Invalid user ID!")

    context.user_data.clear()
    return ConversationHandler.END


async def remove_user_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not controller.is_owner(update.effective_user.id):
        await update.message.reply_text("⛔ Only owner can remove users.")
        return ConversationHandler.END

    if context.args:
        context.user_data['user_id'] = context.args[0]
        return await remove_user_finish(update, context)

    await update.message.reply_text(
        "👥 **Remove User**\n\n"
        "📝 Send me the User ID to remove.\n\n"
        "Type /cancel to stop.",
        parse_mode="Markdown"
    )
    return REMOVEUSER_ID[0]


async def remove_user_finish(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id_str = context.user_data.get('user_id') or update.message.text.strip()

    try:
        user_id = int(user_id_str)
        if user_id == OWNER_ID:
            await update.message.reply_text("❌ Can't remove owner!")
        elif user_id in controller.authorized_users:
            controller.authorized_users.discard(user_id)
            controller.save_bots()
            await update.message.reply_text(f"✅ User `{user_id}` removed!", parse_mode="Markdown")
        else:
            await update.message.reply_text(f"⚠️ User `{user_id}` not found.", parse_mode="Markdown")
    except ValueError:
        await update.message.reply_text("❌ Invalid user ID!")

    context.user_data.clear()
    return ConversationHandler.END


async def list_users(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not controller.is_authorized(update.effective_user.id):
        await update.message.reply_text("Not authorized.")
        return

    if not controller.authorized_users:
        await update.message.reply_text("📭 No authorized users.")
        return

    text = "👥 **Authorized Users:**\n\n"
    for uid in controller.authorized_users:
        role = "👑 Owner" if uid == OWNER_ID else "⭐ Sudo" if uid in controller.sudo_users else "👤 User"
        text += f"• `{uid}` - {role}\n"

    await update.message.reply_text(text, parse_mode="Markdown")


async def add_sudo_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not controller.is_owner(update.effective_user.id):
        await update.message.reply_text("⛔ Only owner can add sudo users.")
        return

    if not context.args:
        await update.message.reply_text("Usage: /addsudo <user_id>")
        return

    try:
        user_id = int(context.args[0])
        controller.add_sudo(user_id)
        await update.message.reply_text(f"✅ User `{user_id}` is now sudo!", parse_mode="Markdown")
    except ValueError:
        await update.message.reply_text("❌ Invalid user ID!")


async def remove_sudo_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not controller.is_owner(update.effective_user.id):
        await update.message.reply_text("⛔ Only owner can remove sudo users.")
        return

    if not context.args:
        await update.message.reply_text("Usage: /removesudo <user_id>")
        return

    try:
        user_id = int(context.args[0])
        controller.remove_sudo(user_id)
        await update.message.reply_text(f"✅ User `{user_id}` removed from sudo!", parse_mode="Markdown")
    except ValueError:
        await update.message.reply_text("❌ Invalid user ID!")


async def list_sudo_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not controller.is_authorized(update.effective_user.id):
        await update.message.reply_text("Not authorized.")
        return

    if not controller.sudo_users:
        await update.message.reply_text("📭 No sudo users.")
        return

    text = "⭐ **Sudo Users:**\n\n"
    for uid in controller.sudo_users:
        text += f"• `{uid}`\n"

    await update.message.reply_text(text, parse_mode="Markdown")


async def grant_cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not controller.is_owner(update.effective_user.id):
        await update.message.reply_text("⛔ Only owner can grant permissions.")
        return ConversationHandler.END

    if len(context.args) >= 2:
        context.user_data['grant_user_id'] = context.args[0]
        context.user_data['grant_permission'] = context.args[1].lower()
        return await grant_cmd_finish(update, context)

    await update.message.reply_text(
        "🔐 **Grant Permission**\n\n"
        "📝 Send me the User ID.\n\n"
        "Type /cancel to stop.",
        parse_mode="Markdown"
    )
    return GRANT_USER_ID


async def grant_got_user_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id_str = update.message.text.strip()
    try:
        int(user_id_str)
    except ValueError:
        await update.message.reply_text("❌ Invalid User ID. Try again.")
        return GRANT_USER_ID

    context.user_data['grant_user_id'] = user_id_str
    perm_list = "Available: " + ", ".join(AVAILABLE_PERMISSIONS) + ", all"

    await update.message.reply_text(f"✅ Got it!\n\n{perm_list}\n\n📝 Which permission?", parse_mode="Markdown")
    return GRANT_PERMISSION


async def grant_cmd_finish(update: Update, context: ContextTypes.DEFAULT_TYPE):
    permission = context.user_data.get('grant_permission') or update.message.text.strip().lower()
    user_id_str = context.user_data['grant_user_id']

    try:
        user_id = int(user_id_str)
        if permission not in AVAILABLE_PERMISSIONS and permission != "all":
            await update.message.reply_text(f"❌ Invalid permission. Available: {', '.join(AVAILABLE_PERMISSIONS)}, all")
            context.user_data.clear()
            return ConversationHandler.END

        if permission == "all":
            for perm in AVAILABLE_PERMISSIONS:
                controller.grant_permission(user_id, perm)
            await update.message.reply_text(f"✅ Granted ALL permissions to `{user_id}`!", parse_mode="Markdown")
        else:
            controller.grant_permission(user_id, permission)
            await update.message.reply_text(f"✅ Granted `{permission}` to `{user_id}`!", parse_mode="Markdown")
    except ValueError:
        await update.message.reply_text("❌ Invalid user ID.")

    context.user_data.clear()
    return ConversationHandler.END


async def revoke_cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not controller.is_owner(update.effective_user.id):
        await update.message.reply_text("⛔ Only owner can revoke permissions.")
        return ConversationHandler.END

    if len(context.args) >= 2:
        context.user_data['revoke_user_id'] = context.args[0]
        context.user_data['revoke_permission'] = context.args[1].lower()
        return await revoke_cmd_finish(update, context)

    await update.message.reply_text(
        "🔐 **Revoke Permission**\n\n"
        "📝 Send me the User ID.\n\n"
        "Type /cancel to stop.",
        parse_mode="Markdown"
    )
    return REVOKE_USER_ID


async def revoke_got_user_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id_str = update.message.text.strip()
    try:
        int(user_id_str)
    except ValueError:
        await update.message.reply_text("❌ Invalid User ID. Try again.")
        return REVOKE_USER_ID

    context.user_data['revoke_user_id'] = user_id_str
    perm_list = "Available: " + ", ".join(AVAILABLE_PERMISSIONS) + ", all"

    await update.message.reply_text(f"✅ Got it!\n\n{perm_list}\n\n📝 Which permission to revoke?", parse_mode="Markdown")
    return REVOKE_PERMISSION


async def revoke_cmd_finish(update: Update, context: ContextTypes.DEFAULT_TYPE):
    permission = context.user_data.get('revoke_permission') or update.message.text.strip().lower()
    user_id_str = context.user_data['revoke_user_id']

    try:
        user_id = int(user_id_str)
        if permission == "all":
            controller.user_permissions[user_id] = set()
            controller.save_bots()
            await update.message.reply_text(f"✅ Revoked ALL permissions from `{user_id}`!", parse_mode="Markdown")
        else:
            controller.revoke_permission(user_id, permission)
            await update.message.reply_text(f"✅ Revoked `{permission}` from `{user_id}`!", parse_mode="Markdown")
    except ValueError:
        await update.message.reply_text("❌ Invalid user ID.")

    context.user_data.clear()
    return ConversationHandler.END


async def perms_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not controller.is_authorized(update.effective_user.id):
        await update.message.reply_text("Not authorized.")
        return

    if context.args:
        try:
            user_id = int(context.args[0])
        except ValueError:
            await update.message.reply_text("❌ Invalid user ID.")
            return
    else:
        user_id = update.effective_user.id

    perms = controller.get_user_permissions(user_id)
    if not perms:
        await update.message.reply_text(f"📭 User `{user_id}` has no permissions.", parse_mode="Markdown")
    else:
        await update.message.reply_text(f"🔐 User `{user_id}` permissions: {', '.join(perms)}", parse_mode="Markdown")


async def add_nc_template(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not controller.is_authorized(user_id):
        await update.message.reply_text("Not authorized.")
        return

    if not context.args:
        await update.message.reply_text("Usage: /addnc <template>\n\nUse {target} as placeholder.")
        return

    template = " ".join(context.args)
    if user_id not in controller.user_nc_templates:
        controller.user_nc_templates[user_id] = []
    controller.user_nc_templates[user_id].append(template)
    controller.save_templates()
    await update.message.reply_text(f"✅ NC template added! Your total: {len(controller.user_nc_templates[user_id])}")


async def list_nc_templates(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not controller.is_authorized(user_id):
        await update.message.reply_text("Not authorized.")
        return

    templates = controller.get_nc_templates(user_id)
    if not templates:
        await update.message.reply_text("📭 You have no NC templates. Use /addnc to add one.")
        return

    text = "📝 **Your NC Templates:**\n\n"
    for i, t in enumerate(templates[:20], 1):
        text += f"{i}. {t[:50]}...\n"

    await update.message.reply_text(text, parse_mode="Markdown")


async def remove_nc_template(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not controller.is_authorized(user_id):
        await update.message.reply_text("Not authorized.")
        return

    templates = controller.get_nc_templates(user_id)
    if not templates:
        await update.message.reply_text("📭 You have no NC templates to remove.")
        return

    if not context.args:
        text = "📝 **Your NC Templates:**\n\n"
        for i, t in enumerate(templates, 1):
            text += f"{i}. {t[:50]}...\n"
        text += "\nUsage: /removenc <number> or /removenc all"
        await update.message.reply_text(text, parse_mode="Markdown")
        return

    arg = context.args[0].lower()
    if arg == "all":
        controller.user_nc_templates[user_id] = []
        controller.save_templates()
        await update.message.reply_text("✅ All your NC templates removed!")
    else:
        try:
            index = int(arg) - 1
            if 0 <= index < len(templates):
                removed = controller.user_nc_templates[user_id].pop(index)
                controller.save_templates()
                await update.message.reply_text(f"✅ NC template removed: {removed[:50]}...")
            else:
                await update.message.reply_text("❌ Invalid template number.")
        except ValueError:
            await update.message.reply_text("❌ Please provide a valid number or 'all'.")


async def add_spam_template(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not controller.is_authorized(user_id):
        await update.message.reply_text("Not authorized.")
        return

    if not context.args:
        await update.message.reply_text("Usage: /addspam <template>\n\nUse {target} as placeholder.")
        return

    template = " ".join(context.args)
    if user_id not in controller.user_spam_templates:
        controller.user_spam_templates[user_id] = []
    controller.user_spam_templates[user_id].append(template)
    controller.save_templates()
    await update.message.reply_text(f"✅ Spam template added! Your total: {len(controller.user_spam_templates[user_id])}")


async def list_spam_templates(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not controller.is_authorized(user_id):
        await update.message.reply_text("Not authorized.")
        return

    templates = controller.get_spam_templates(user_id)
    if not templates:
        await update.message.reply_text("📭 You have no Spam templates. Use /addspam to add one.")
        return

    text = "📝 **Your Spam Templates:**\n\n"
    for i, t in enumerate(templates[:20], 1):
        text += f"{i}. {t[:50]}...\n"

    await update.message.reply_text(text, parse_mode="Markdown")


async def remove_spam_template(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if not controller.is_authorized(user_id):
        await update.message.reply_text("Not authorized.")
        return

    templates = controller.get_spam_templates(user_id)
    if not templates:
        await update.message.reply_text("📭 You have no Spam templates to remove.")
        return

    if not context.args:
        text = "📝 **Your Spam Templates:**\n\n"
        for i, t in enumerate(templates, 1):
            text += f"{i}. {t[:50]}...\n"
        text += "\nUsage: /removespam <number> or /removespam all"
        await update.message.reply_text(text, parse_mode="Markdown")
        return

    arg = context.args[0].lower()
    if arg == "all":
        controller.user_spam_templates[user_id] = []
        controller.save_templates()
        await update.message.reply_text("✅ All your Spam templates removed!")
    else:
        try:
            index = int(arg) - 1
            if 0 <= index < len(templates):
                removed = controller.user_spam_templates[user_id].pop(index)
                controller.save_templates()
                await update.message.reply_text(f"✅ Spam template removed: {removed[:50]}...")
            else:
                await update.message.reply_text("❌ Invalid template number.")
        except ValueError:
            await update.message.reply_text("❌ Please provide a valid number or 'all'.")


def main():
    controller_token = "8492426300:AAHpPIFgEOw7a_YOSx_-vpu2qRfa_0a1cpU"

    app = Application.builder().token(controller_token).build()

    addbot_handler = ConversationHandler(
        entry_points=[CommandHandler("addbot", add_bot_start)],
        states={ADDBOT_TOKEN[0]: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_bot_finish)]},
        fallbacks=[CommandHandler("cancel", cancel)],
    )

    removebot_handler = ConversationHandler(
        entry_points=[CommandHandler("removebot", remove_bot_start)],
        states={REMOVEBOT_ID[0]: [MessageHandler(filters.TEXT & ~filters.COMMAND, remove_bot_finish)]},
        fallbacks=[CommandHandler("cancel", cancel)],
    )

    startbot_handler = ConversationHandler(
        entry_points=[CommandHandler("startbot", start_bot_cmd_start)],
        states={STARTBOT_ID[0]: [MessageHandler(filters.TEXT & ~filters.COMMAND, start_bot_finish)]},
        fallbacks=[CommandHandler("cancel", cancel)],
    )

    stopbot_handler = ConversationHandler(
        entry_points=[CommandHandler("stopbot", stop_bot_cmd_start)],
        states={STOPBOT_ID[0]: [MessageHandler(filters.TEXT & ~filters.COMMAND, stop_bot_finish)]},
        fallbacks=[CommandHandler("cancel", cancel)],
    )

    adduser_handler = ConversationHandler(
        entry_points=[CommandHandler("adduser", add_user_start)],
        states={ADDUSER_ID[0]: [MessageHandler(filters.TEXT & ~filters.COMMAND, add_user_finish)]},
        fallbacks=[CommandHandler("cancel", cancel)],
    )

    removeuser_handler = ConversationHandler(
        entry_points=[CommandHandler("removeuser", remove_user_start)],
        states={REMOVEUSER_ID[0]: [MessageHandler(filters.TEXT & ~filters.COMMAND, remove_user_finish)]},
        fallbacks=[CommandHandler("cancel", cancel)],
    )

    grant_handler = ConversationHandler(
        entry_points=[CommandHandler("grant", grant_cmd_start)],
        states={
            GRANT_USER_ID: [MessageHandler(filters.TEXT & ~filters.COMMAND, grant_got_user_id)],
            GRANT_PERMISSION: [MessageHandler(filters.TEXT & ~filters.COMMAND, grant_cmd_finish)],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
    )

    revoke_handler = ConversationHandler(
        entry_points=[CommandHandler("revoke", revoke_cmd_start)],
        states={
            REVOKE_USER_ID: [MessageHandler(filters.TEXT & ~filters.COMMAND, revoke_got_user_id)],
            REVOKE_PERMISSION: [MessageHandler(filters.TEXT & ~filters.COMMAND, revoke_cmd_finish)],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
    )

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(addbot_handler)
    app.add_handler(removebot_handler)
    app.add_handler(CommandHandler("listbots", list_bots))
    app.add_handler(CommandHandler("botinfo", bot_info_cmd))
    app.add_handler(startbot_handler)
    app.add_handler(stopbot_handler)
    app.add_handler(CommandHandler("startall", start_all))
    app.add_handler(CommandHandler("stopall", stop_all))
    app.add_handler(adduser_handler)
    app.add_handler(removeuser_handler)
    app.add_handler(CommandHandler("listusers", list_users))
    app.add_handler(CommandHandler("status", status))
    app.add_handler(grant_handler)
    app.add_handler(revoke_handler)
    app.add_handler(CommandHandler("perms", perms_cmd))
    app.add_handler(CommandHandler("powers", powers_cmd))
    app.add_handler(CommandHandler("addnc", add_nc_template))
    app.add_handler(CommandHandler("listnc", list_nc_templates))
    app.add_handler(CommandHandler("removenc", remove_nc_template))
    app.add_handler(CommandHandler("addspam", add_spam_template))
    app.add_handler(CommandHandler("listspam", list_spam_templates))
    app.add_handler(CommandHandler("removespam", remove_spam_template))
    app.add_handler(CommandHandler("addsudo", add_sudo_cmd))
    app.add_handler(CommandHandler("removesudo", remove_sudo_cmd))
    app.add_handler(CommandHandler("listsudo", list_sudo_cmd))

    logger.info("Multi-Bot Controller HYPER-X starting...")
    print("╔══════════════════════════════════════════╗")
    print("║   ⚡ 𝐇𝐘𝐏𝐄𝐑-𝐗 𝐌𝐮𝐥𝐭𝐢-𝐁𝐨𝐭 𝐂𝐨𝐧𝐭𝐫𝐨𝐥𝐥𝐞𝐫 𝐃𝐄𝐕 (@god_olds) ⚡   ║")
    print("╚══════════════════════════════════════════╝")
    print("Send /start to your controller bot to begin.")

    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
