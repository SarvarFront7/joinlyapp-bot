import asyncio
import logging
import os
import aiohttp
import time
from aiogram import Bot, Dispatcher, types
from aiogram.filters import CommandStart
from aiogram.types import ReplyKeyboardMarkup, KeyboardButton, WebAppInfo, InlineKeyboardMarkup, InlineKeyboardButton
from dotenv import load_dotenv
from typing import Optional

logging.basicConfig(level=logging.INFO, format='[%(asctime)s] %(levelname)s: %(message)s')

# .env fayldan o‘zgaruvchilarni yuklash
load_dotenv()

# BOT token: .env yoki muhitdan oling (fallback faqat placeholder)
TOKEN = os.getenv("BOT_TOKEN", "TOKEN")
BACKEND_URL = os.getenv("BACKEND_URL", "https://joinlyapp-backend.onrender.com")

async def main():
    if not TOKEN or TOKEN == "TOKEN":
        raise RuntimeError("Set BOT_TOKEN env var or replace TOKEN with your bot token.")

    bot = Bot(token=TOKEN)
    dp = Dispatcher()

    # Barcha foydalanuvchilar uchun buyruqlar va doimiy "Open App" menyu tugmasini o'rnatish
    try:
        versioned_url = f"https://joinlyapp.vercel.app?v={int(time.time())}"
        await bot.set_my_commands([
            types.BotCommand(command='start', description='Boshlash'),
            types.BotCommand(command='profile', description='Profil'),
        ])
        await bot.set_chat_menu_button(
            menu_button=types.MenuButtonWebApp(
                text="Open App",
                web_app=WebAppInfo(url=versioned_url)
            )
        )
    except Exception:
        logging.exception("Failed to set bot commands/menu button")

    # Background task: membership recheck
    async def membership_watcher():
        while True:
            try:
                await recheck_memberships(bot)
            except Exception:
                logging.exception("membership_watcher error")
            await asyncio.sleep(60)

    asyncio.create_task(membership_watcher())

    @dp.message(CommandStart())
    async def cmd_start(message: types.Message):
        try:
            # Har qanday foydalanuvchi uchun ishlaydi (cheklov yo'q)
            user = message.from_user
            full_name = user.full_name if hasattr(user, 'full_name') else f"{user.first_name or ''} {user.last_name or ''}".strip()

            welcome_text = (
                "JoinlyApp’ga xush kelibsiz! Buyurtmalar yarating, bajarib kredit oling, profilni boshqaring, do‘stlarni taklif qiling, hammasi tez, xavfsiz, oson, hozir darhol boshlang."
            )

            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="Open App", web_app=WebAppInfo(url=f"https://joinlyapp.vercel.app?v={int(time.time())}"))]
            ])

            # Avval xush kelibsiz posti va tagida tugmani yuboramiz
            await safe_answer(message, welcome_text, reply_markup=kb)

            # So'ngra backend bilan sinxronlash (xato bo'lsa, foydalanuvchiga bildiramiz)
            try:
                await sync_user_record(bot, user)
            except Exception:
                logging.exception("sync_user_record failed on /start")
                await safe_answer(message, "ℹ️ Backend bilan aloqa yo‘q, keyinroq urinib ko‘ring.")
        except Exception:
            logging.exception("/start handler error")
            await safe_answer(message, "Kutilmagan xatolik yuz berdi. Keyinroq urinib ko'ring.")

    @dp.message(lambda m: m.text and m.text.lower() == "/profile")
    async def cmd_profile(message: types.Message):
        try:
            user = message.from_user
            full_name = user.full_name if hasattr(user, 'full_name') else f"{user.first_name or ''} {user.last_name or ''}".strip()

            # Sinxronlash (xato bo'lsa, davom etamiz)
            try:
                await sync_user_record(bot, user)
            except Exception:
                logging.exception("sync_user_record failed on /profile")
                await safe_answer(message, "ℹ️ Backend bilan aloqa yo‘q, keyinroq urinib ko‘ring.")

            # Backenddan statistika olish
            credits = None
            completed = None
            placed = None
            try:
                url = f"{BACKEND_URL}/bot/users/{user.id}"
                headers = {"Authorization": f"Bot {TOKEN}", "Content-Type": "application/json"}
                async with aiohttp.ClientSession() as session:
                    async with session.get(url, headers=headers, timeout=10) as resp:
                        data = await resp.json()
                        if data and data.get('ok') and data.get('user'):
                            u = data['user']
                            credits = u.get('credits')
                            completed = u.get('completed_orders')
                            placed = u.get('placed_orders')
            except Exception:
                logging.exception("fetch user stats failed")

            # Profil rasmi: eng so'nggi suratni olishga harakat qilamiz
            photo_url = None
            try:
                ups = await bot.get_user_profile_photos(user_id=user.id, limit=1)
                if ups.total_count > 0 and ups.photos:
                    last_sizes = ups.photos[0]
                    largest = last_sizes[-1]
                    file = await bot.get_file(largest.file_id)
                    if file and file.file_path:
                        photo_url = f"https://api.telegram.org/file/bot{TOKEN}/{file.file_path}"
            except Exception:
                logging.info("No profile photo or fetch failed for user_id=%s", user.id)

            stats_lines = []
            if credits is not None:
                stats_lines.append(f"💰 Kreditlar: {credits}")
            if completed is not None:
                stats_lines.append(f"✅ Bajarilgan: {completed}")
            if placed is not None:
                stats_lines.append(f"📝 Joylashtirilgan: {placed}")

            stats_block = ("\n" + "\n".join(stats_lines)) if stats_lines else ""

            caption = (
                f"👤 {full_name or 'Noma’lum'}\n"
                f"🆔 ID: {user.id}\n"
                f"💬 Username: @{user.username if user.username else '—'}{stats_block}\n\n"
                f"Profilingiz ilovada ham ko‘rinadi."
            )

            if photo_url:
                try:
                    await bot.send_photo(chat_id=message.chat.id, photo=photo_url, caption=caption)
                    return
                except Exception:
                    logging.exception("send_photo failed, fallback to text")

            await safe_answer(message, caption)
        except Exception:
            logging.exception("/profile handler error")
            await safe_answer(message, "Profilni ko‘rsatishda xatolik. Birozdan so‘ng urinib ko‘ring.")

    @dp.message()
    async def any_text(message: types.Message):
        try:
            if message.chat.type != 'private':
                return
            keyboard = ReplyKeyboardMarkup(
                keyboard=[[KeyboardButton(text="Open App", web_app=WebAppInfo(url=f"https://joinlyapp.vercel.app?v={int(time.time())}"))]],
                resize_keyboard=True
            )
            await safe_answer(message, "Ilovani ochish uchun tugmani bosing.", reply_markup=keyboard)
        except Exception:
            logging.exception("any_text handler error")

    print("✅ Bot ishga tushdi...")
    try:
        await dp.start_polling(bot)
    except Exception:
        logging.exception("Polling error")


async def safe_answer(message: types.Message, text: str, **kwargs):
    """Xatolarsiz javob qaytarish (foydalanuvchi block qilgan bo‘lsa ham bot yiqilmasin)."""
    try:
        await message.answer(text, **kwargs)
    except Exception:
        # Masalan, foydalanuvchi botni block qilgan bo‘lishi mumkin
        logging.exception("Failed to send message to user_id=%s", getattr(message.from_user, 'id', None))


async def get_profile_photo_url(bot: Bot, user_id: int) -> Optional[str]:
    """Foydalanuvchining eng katta profil suratini URL ko'rinishida qaytaradi, agar mavjud bo'lsa."""
    try:
        ups = await bot.get_user_profile_photos(user_id=user_id, limit=1)
        if ups.total_count > 0 and ups.photos:
            last_sizes = ups.photos[0]
            largest = last_sizes[-1]
            file = await bot.get_file(largest.file_id)
            if file and file.file_path:
                return f"https://api.telegram.org/file/bot{TOKEN}/{file.file_path}"
    except Exception:
        logging.info("No profile photo or fetch failed for user_id=%s", user_id)
    return None


async def sync_user_record(bot: Bot, user: types.User) -> None:
    """Foydalanuvchi yozuvini backend bilan sinxronlash (yangi bo'lsa yaratadi, bo'lmasa yangilaydi)."""
    try:
        photo_url = await get_profile_photo_url(bot, user.id)
        payload = {
            "user_id": user.id,
            "first_name": user.first_name,
            "last_name": user.last_name,
            "username": user.username,
        }
        if photo_url:
            payload["photo_url"] = photo_url

        url = f"{BACKEND_URL}/bot/users/sync"
        headers = {"Authorization": f"Bot {TOKEN}", "Content-Type": "application/json"}
        async with aiohttp.ClientSession() as session:
            async with session.post(url, json=payload, headers=headers, timeout=10) as resp:
                # 200-OK kutiladi, lekin xatoda ham bot yiqilmasin
                if resp.status >= 400:
                    txt = await resp.text()
                    logging.warning("sync_user_record failed: %s %s", resp.status, txt)
    except Exception:
        logging.exception("sync_user_record exception")


async def recheck_memberships(bot: Bot) -> None:
    """Fetch pending memberships from backend and reconcile with Telegram state.
    Penalize (-20) when user is no longer a member; reward (+5) when rejoined after penalty.
    """
    headers = {"Authorization": f"Bot {TOKEN}", "Content-Type": "application/json"}
    try:
        url = f"{BACKEND_URL}/bot/memberships/pending?older_sec=600"
        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=headers, timeout=15) as resp:
                data = await resp.json()
                if not data or not data.get('ok'):
                    return
                items = data.get('items') or []
                for m in items:
                    user_id = m.get('user_id')
                    chat = m.get('chat')
                    status = m.get('status')
                    if not user_id or not chat:
                        continue
                    # Check current membership via Telegram
                    is_member_now = False
                    try:
                        cm = await bot.get_chat_member(chat_id=chat, user_id=user_id)
                        st = getattr(cm, 'status', None)
                        if st in {"member", "administrator", "creator"}:
                            is_member_now = True
                    except Exception:
                        # If cannot fetch, skip and touch later
                        pass

                    # Decide action
                    if is_member_now and status != 'member':
                        # Rejoined -> maybe give +5
                        try:
                            async with aiohttp.ClientSession() as s2:
                                await s2.post(f"{BACKEND_URL}/bot/memberships/rejoined", json={"user_id": user_id, "chat": chat}, headers=headers, timeout=10)
                        except Exception:
                            pass
                    elif (not is_member_now) and status != 'left':
                        # Left after completion -> penalize -20
                        try:
                            async with aiohttp.ClientSession() as s2:
                                await s2.post(f"{BACKEND_URL}/bot/memberships/penalize", json={"user_id": user_id, "chat": chat}, headers=headers, timeout=10)
                        except Exception:
                            pass
                    else:
                        # Touch to move next check window
                        try:
                            async with aiohttp.ClientSession() as s2:
                                await s2.post(f"{BACKEND_URL}/bot/memberships/touch", json={"user_id": user_id, "chat": chat}, headers=headers, timeout=10)
                        except Exception:
                            pass
    except Exception:
        logging.exception("recheck_memberships failed")

if __name__ == "__main__":
    asyncio.run(main())
