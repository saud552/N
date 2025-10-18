from telegram import Update
from telegram.ext import ContextTypes
from .config import ADMIN_IDS


def owner_only(func):
    async def wrapper(*args, **kwargs):
        update = None
        for arg in args:
            if isinstance(arg, Update):
                update = arg
                break
        if not update:
            for value in kwargs.values():
                if isinstance(value, Update):
                    update = value
                    break

        uid = None
        if update:
            if update.message:
                uid = update.message.from_user.id
            elif getattr(update, 'callback_query', None):
                uid = update.callback_query.from_user.id

        if uid not in ADMIN_IDS:
            if update and getattr(update, 'callback_query', None):
                await update.callback_query.answer('⛔ هذا البوت مخصص للمالك فقط.', show_alert=True)
            elif update and update.message:
                await update.message.reply_text('⛔ هذا البوت مخصص للمالك فقط.')
            return

        return await func(*args, **kwargs)

    return wrapper
